"""Did the benchmark's required facts reach the model? Splits a failed answer into a retrieval or an answer problem.

Each fact of a benchmark case is anchored to the passage that states it. A fact is:

- seen: its passage (or an expansion of it) was in the model's context, or its quote was in a passage of the
  same document
- figures: neither, but every number in the fact sits in one context passage; another passage may state the
  same fact, so this needs a manual read
- missing: neither
"""

import json
import re

from scripts.rag_assistant.research_agent.utils.citations import EXPANSIONS, comparable, contains
from scripts.retrieval.refs import parse

NUMBER = re.compile(r"\d+(?:[.,]\d+)*")


def ref_of(passage_id):
    """The ref the model sees for a passage ID (`...:<snapshot_id>:<hash>:<position>`), as `refs.passage_ref` builds it."""
    parts = passage_id.split(":")
    return f"P{parts[-3]}.{parts[-1]}"


def base_ref(ref):
    """An expanded read (`-context`, `-table`) stands for the passage it was expanded from."""
    parsed = parse(ref)
    return parsed.passage_ref if parsed and parsed.expansion in EXPANSIONS else ref


def context_passages(context):
    """{ref: comparable text} from a saved answer's context, whose entries read `[REF] {passage JSON}`."""
    passages = {}
    for entry in context:
        ref, _, payload = entry.partition("] ")
        try:
            text = json.loads(payload).get("text") or ""
        except ValueError:
            text = payload  # a passage that is not JSON is still searchable as text
        passages[ref.lstrip("[")] = comparable(text)
    return passages


def snapshot(ref):
    return ref.split(".", 1)[0]


def numbers(text):
    # Thousands separators are dropped so "1,045" and "1045" match.
    return {n.replace(",", "") for n in NUMBER.findall(text)}


def has_numbers(text, wanted):
    return all(contains(re.sub(r"(?<=\d),(?=\d{3})", "", text), n) for n in wanted)


def fact_status(passage_ids, quotes, fact, passages):
    refs = {ref_of(p) for p in passage_ids}
    if refs & {base_ref(ref) for ref in passages}:
        return "seen"
    # A quote is checked only in the same document: short quotes like "all items index increased 2.4 percent"
    # recur in other months' bulletins.
    documents = {snapshot(ref) for ref in refs}
    same_document = [text for ref, text in passages.items() if snapshot(ref) in documents]
    if any(contains(text, comparable(q)) for text in same_document for q in quotes):
        return "seen"
    wanted = numbers(fact)
    if wanted and any(has_numbers(text, wanted) for text in passages.values()):
        return "figures"
    return "missing"


def facts_seen(case, context):
    """{fact_id: status} for one case, given the context of its first and final runs."""
    passages = context_passages(context)
    quotes = {}
    for i, item in enumerate(case.get("evidence") or [], 1):  # load_cases numbers facts f1, f2, ... in this order
        quotes.setdefault(f"f{i}", []).append(item["quote"])
    anchored = {}
    for passage_id, fact_ids in (case.get("anchors") or {}).items():
        for fact_id in fact_ids:
            anchored.setdefault(fact_id, []).append(passage_id)
    return {fact_id: fact_status(anchored.get(fact_id, []), quotes.get(fact_id, []), fact, passages)
            for fact_id, fact in (case.get("facts") or {}).items()}


def failure_kind(seen, final_pass):
    """Why a failed answer failed: a fact never reached the model, may not have, or reached it and was left out."""
    if final_pass:
        return None
    if not seen:
        return "no_reference_facts"
    statuses = set(seen.values())
    return "retrieval" if "missing" in statuses else "check" if "figures" in statuses else "answer"
