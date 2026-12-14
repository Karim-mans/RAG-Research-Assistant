"""Read saved research-agent runs for the investigator's tools."""

from pathlib import Path

from scripts.rag_assistant.research_agent.utils.saved_run import load_saved_run
from scripts.retrieval import refs

from .objects import RunTrace

# Additional fields a run may capture. The expected answer stays in the evaluation data.
STAGES = ("searches", "model_calls")


def load_trace(path: Path, run_id: str) -> RunTrace:
    """Load a saved run once when the tools open it."""
    return RunTrace.from_saved_run(load_saved_run(path, run_id))


def _group_by_source(run):
    groups = {}
    for ref, passage in run.passages_by_ref.items():
        p = passage.model_dump(exclude_unset=True)
        source = p.get("document_id") or p.get("canonical_url") or p.get("title") or ref
        parsed = refs.parse(ref)
        section = p.get("section") or (parsed.section if parsed else "body")
        edition = p.get("reference_period") or p.get("edition_id")
        groups.setdefault((p.get("source_id"), source, edition, section), []).append({**p, "ref": ref})
    return groups


def _overlap(a, b):
    """Paragraph numbers are inclusive within the same document, edition, and section."""
    first, last = a.get("paragraph_start"), a.get("paragraph_end")
    other_first, other_last = b.get("paragraph_start"), b.get("paragraph_end")
    if not all(isinstance(n, int) for n in (first, last, other_first, other_last)):
        return False
    return first <= other_last and other_first <= last


def source_differences(working, suspect):
    before, after = _group_by_source(working), _group_by_source(suspect)
    differences = []
    for key in dict.fromkeys((*before, *after)):
        old, new = before.get(key, []), after.get(key, [])
        if old != new:
            overlaps = [{"working": a["ref"], "suspect": b["ref"]}
                        for a in old for b in new if _overlap(a, b)]
            differences.append({"source": key[1], "section": key[3], "working": old,
                                "suspect": new, "overlapping_spans": overlaps})
    return differences
