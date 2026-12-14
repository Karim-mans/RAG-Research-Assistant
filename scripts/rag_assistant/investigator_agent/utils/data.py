"""Read observations from the research agent's JSONL export."""

import json
from pathlib import Path

from scripts.retrieval import refs

from .objects import RunTrace

# Additional fields a run may capture. The expected answer stays in the evaluation data.
STAGES = ("searches", "model_calls")


def load_run(path: Path, run_id: str) -> dict:
    with path.open(encoding="utf-8") as file:
        for line in file:
            if not line.strip():
                continue
            row = json.loads(line)
            if row["run_id"] != run_id:
                continue
            run = {key: row[key] for key in ("run_id", "question", "actual_answer")}
            run["model_visible_context"] = row["context"]
            if not isinstance(row["context"], list):
                raise ValueError("The saved context must be a list.")
            for key in ("cited", "tool_calls", "rerank_model", "rerank_calls", "archive", "coverage", *STAGES):
                value = row.get(key)
                if value is None:
                    continue
                # The evaluation collector saves a count under the same key as detailed traces.
                if key == "model_calls" and not isinstance(value, dict):
                    if type(value) is not int or value < 0:
                        raise ValueError("The saved model_calls must be a nonnegative integer or a JSON object.")
                    run["model_call_count"] = value
                    continue
                if key == "tool_calls" and not isinstance(value, list):
                    raise ValueError("The saved tool_calls must be a list.")
                if key in STAGES and not isinstance(value, dict):
                    raise ValueError(f"The saved {key} must be a JSON object.")
                run[key] = value
            if isinstance(row.get("model_contexts"), dict):
                run["model_calls"] = row["model_contexts"]
            return run
    raise KeyError(f"Run {run_id!r} was not found in {path}")


def load_trace(path: Path, run_id: str) -> RunTrace:
    """Parse the collector's passage references once when the tools open a run."""
    run = load_run(path, run_id)
    return RunTrace(**run, passages_by_ref=passages_by_ref(run))


def passages_by_ref(run: dict | RunTrace) -> dict:
    """Read structured passages or the collector's '[ref] {JSON}' lines. Skip status messages."""
    if isinstance(run, RunTrace):
        return {ref: p.model_dump(exclude_unset=True) for ref, p in run.passages_by_ref.items()}
    passages = {}
    for entry in run["model_visible_context"]:
        if isinstance(entry, dict):
            ref = entry.get("ref") or entry.get("passage_id")
            passage = entry
        elif isinstance(entry, str) and entry.startswith("["):
            ref, _, payload = entry.partition("]")
            try:
                passage = json.loads(payload)
            except ValueError:
                continue
        else:
            continue
        if isinstance(ref, str) and isinstance(passage, dict) and isinstance(passage.get("text"), str):
            passages[ref.strip().strip("[]")] = passage
    return passages


def _group_by_source(run):
    groups = {}
    for ref, p in passages_by_ref(run).items():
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
