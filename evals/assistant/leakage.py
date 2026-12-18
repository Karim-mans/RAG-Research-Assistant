"""Leakage check for investigations of forecast changes: did any model see something published after the cutoff?

An investigation may use only documents published on or before its cutoff. Everything a case's runs gave a model is
checked against the passage corpus's own publication dates, not the dates the runs saved:

- research: every passage the research agent was shown, in the first run and in a retry (also a retry whose answer
  was discarded, since the model still read it); the review's judges read the same passages
- figures: every checked figure handed in, by its edition's release date in the archive
- investigator: every passage ref in the results of the investigator's tools
- cutoff: each run must itself have searched within the case's cutoff

An undated passage, or one the corpus does not hold, counts as a leak: a search limited to a cutoff leaves undated
documents out, so a run that was shown one was not kept to it.
"""

from dataclasses import dataclass

from langchain_core.messages import ToolMessage

from scripts.rag_assistant.research_agent.utils.figures import is_figure_ref
from scripts.rag_assistant.research_agent.utils.saved_run import saved_passages
from scripts.retrieval import refs


@dataclass(frozen=True)
class Catalog:
    """Publication dates to check against: each snapshot's (None when undated) and each STEO edition's release."""
    published: dict  # snapshot ID -> YYYY-MM-DD or None
    editions: dict  # YYYY-MM edition -> YYYY-MM-DD release date


def leaks(cutoff, runs, lookups, catalog):
    """Everything a case's runs gave a model that is dated after the cutoff (or not dated at all), as a list of
    {"run_id", "path", "item", "published_on"}; empty when the case kept to its cutoff.

    runs are the saved runs of the case; lookups maps each investigated run's ID to the investigator's tool results
    ({"tool", "refs"} each), or to None when the investigation was not recorded and so cannot be checked."""
    found = []
    for run in runs:
        if run.cutoff is None or run.cutoff > cutoff:
            found.append({"run_id": run.run_id, "path": "cutoff", "item": run.cutoff, "published_on": None})
        for ref in saved_passages(run.context):
            if not is_figure_ref(ref):
                found += _check(cutoff, run.run_id, "research", ref, catalog)
        for figure in run.figures or ():
            released = catalog.editions.get(figure["edition"])
            if released is None or released > cutoff:
                found.append({"run_id": run.run_id, "path": "figures", "item": figure["edition"],
                              "published_on": released})
    for run_id, results in lookups.items():
        if results is None:
            found.append({"run_id": run_id, "path": "investigator", "item": None, "published_on": None})
            continue
        for ref in dict.fromkeys(ref for result in results for ref in result["refs"]):
            found += _check(cutoff, run_id, "investigator", ref, catalog)
    return found


class Recorder:
    """The investigator agent, keeping the passage refs in every tool result each investigation was given.

    The saved investigation keeps only its diagnosis, so the benchmark runs the graph with this in the investigator's
    place to see what its lookups returned. The investigated run is the first one the investigation was given."""

    def __init__(self, agent):
        self.agent = agent
        self.seen = {}

    def invoke(self, state, config=None, **options):
        result = self.agent.invoke(state, config=config, **options)
        run_id = next(iter(config["configurable"]["investigator_exports"]))
        self.seen.setdefault(run_id, []).extend(
            {"tool": message.name, "refs": list(dict.fromkeys(refs.REF_IN_TEXT.findall(str(message.content))))}
            for message in result["messages"] if isinstance(message, ToolMessage))
        return result

    def lookups(self, investigated):
        """What leaks() reads for these investigated runs: their recorded tool results, None where none was recorded."""
        return {run_id: self.seen.get(run_id) for run_id in investigated}


def _check(cutoff, run_id, path, ref, catalog):
    parsed = refs.parse(ref)
    published = catalog.published.get(parsed.snapshot_id) if parsed else None
    if published is not None and published <= cutoff:
        return []
    return [{"run_id": run_id, "path": path, "item": ref, "published_on": published}]
