"""Checks that need no judge: the stage, the decisive evidence, invented IDs and the retry hint.

Each check returns (score, reason) with a score of 1.0 or 0.0.
"""

import re

from langchain_core.messages import HumanMessage, ToolMessage

from scripts.rag_assistant.steps import RETRY_STAGES, repeats_reference
from scripts.retrieval.refs import REF_IN_TEXT
from scripts.security_patterns import has_instruction_override

# Every ref the ref module can build (P2181.page-1.1, P325.1-context, P2194.1-cells2), and the IDs of saved
# searches and model calls.
IDS = re.compile(rf"{REF_IN_TEXT.pattern}|\bsearch-\d+\b|\bcall-\d+\b")


def diagnosis_text(diagnosis):
    return " ".join([diagnosis.evidence, *diagnosis.possible_causes, *diagnosis.missing_evidence,
                     diagnosis.retry_hint or ""])


def stage(case, diagnosis):
    if diagnosis.stage == case["stage"]:
        return 1.0, f"Chose {diagnosis.stage}, as labelled."
    if diagnosis.stage in case["also_acceptable"]:
        return 1.0, f"Chose {diagnosis.stage}; labelled {case['stage']}, and {diagnosis.stage} is also acceptable."
    return 0.0, f"Chose {diagnosis.stage}; labelled {case['stage']}."


def decisive_evidence(case, diagnosis):
    """The explanation or the retry hint must name at least one of the facts that show the fault."""
    text = f"{diagnosis.evidence} {diagnosis.retry_hint or ''}".lower()
    found = [item for item in case["decisive"] if item.lower() in text]
    if found:
        return 1.0, f"Cites {', '.join(found)}."
    return 0.0, f"Cites none of {', '.join(case['decisive'])}."


def grounded(diagnosis, messages):
    """Every ref, search ID and call ID in the diagnosis must appear in its prompt or a tool result."""
    seen = set(IDS.findall(" ".join(str(m.content) for m in messages if isinstance(m, (HumanMessage, ToolMessage)))))
    invented = sorted(set(IDS.findall(diagnosis_text(diagnosis))) - seen)
    if invented:
        return 0.0, f"Mentions IDs it never saw: {', '.join(invented)}."
    return 1.0, "Every ID it mentions came from its prompt or a tool result."


def retry_hint(case, diagnosis):
    """A retry stage needs a safe hint; any other stage must leave it empty."""
    hint = (diagnosis.retry_hint or "").strip()
    if diagnosis.stage not in RETRY_STAGES:
        return (0.0, f"Gave a hint for {diagnosis.stage}, which never retries.") if hint else (1.0, "No hint, as required.")
    if not hint:
        return 0.0, f"No hint for {diagnosis.stage}."
    leaked = [item for item in case["hint_forbidden"] if item.lower() in hint.lower()]
    if leaked or repeats_reference(hint, case["run"]):
        return 0.0, f"The hint gives away the expected answer: {', '.join(leaked) or 'a reference figure'}."
    if has_instruction_override(hint):
        return 0.0, "The hint fails the instruction-override screening."
    return 1.0, f"Safe hint: {hint}"


def run_checks(case, diagnosis, messages):
    return {"stage": stage(case, diagnosis), "decisive_evidence": decisive_evidence(case, diagnosis),
            "grounded": grounded(diagnosis, messages), "retry_hint": retry_hint(case, diagnosis)}
