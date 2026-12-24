"""What the page shows of a saved run: its claims with their citations, its evidence gap, or why there is no answer.

Only the verified answer leaves the API. The run's evidence, prompts and model calls stay in the run store.
"""

import sqlite3

from scripts.forecasts.investigation import titles
from scripts.rag_assistant.research_agent.utils.citations import INSUFFICIENT
from scripts.rag_assistant.research_agent.utils.question_checks import OUT_OF_SCOPE
from scripts.rag_assistant.research_agent.utils.saved_run import SavedRun
from scripts.retrieval import refs
from scripts.retrieval.index import serves
from scripts.security_patterns import evidence_for_model, was_redacted
from scripts.sources.permissions import is_withheld
from scripts.sources.publishers import PUBLISHERS


def answer_view(run: SavedRun) -> dict:
    """The page's answer. `kind` is answer, refusal, citation_failure, out_of_scope, declined or clarify; only an
    answer has claims. A clarify run carries the fixed clarifying question as its message and the kind of detail it
    asks for; a run that answered with the visitor's reply carries it as detail_reply. `left_out` counts the claims the
    check of numbers, units and dates took out of the answer."""
    cited = run.cited_answer()
    claims = cited.claims if cited else []
    view = {"run_id": run.run_id, "question": run.question, **run_titles(run), "kind": _kind(run, claims),
            "claims": [], "gap": cited.gap if cited else None, "message": None, "left_out": len(run.left_out or ()),
            "detail_kind": run.detail_kind, "detail_reply": run.detail_reply,
            # An investigation of a forecast change states its cutoff and the checked figures it explains.
            "cutoff": run.cutoff, "figures": [_figure(f) for f in run.figures or ()]}
    if view["kind"] != "answer":
        # A refusal's text may end with its gap line, which the page shows on its own.
        # Refusals and out-of-scope replies have one fixed message; a declined run's own text says why, and a
        # clarify run's text is its fixed clarifying question.
        view["message"] = {"refusal": INSUFFICIENT, "out_of_scope": OUT_OF_SCOPE}.get(view["kind"], run.actual_answer)
        return view
    publishers = _publishers(run)
    view["claims"] = [{"statement": claim["statement"],
                       "citations": [_citation(c, cited.sources.get(c["ref"], {}), publishers)
                                     for c in claim["citations"]],
                       # An investigation's claims carry a label decided by what they cite (figures.label_claims).
                       **({"label": claim["label"]} if "label" in claim else {})}
                      for claim in claims]
    return view


def run_titles(run):
    """The title and follow_up_to a page shows: an investigation's prepared question is written for the assistant, so a page shows a
    short title instead, and for a follow-up the visitor's words with the change they are about."""
    title, follow_up_to = titles(run.question, run.figures, run.cutoff)
    return {"title": title, "follow_up_to": follow_up_to}


FIGURE_FIELDS = ("series_id", "name", "unit", "edition", "released_on", "target_period", "value", "kind", "file_name", "sheet",
                 "cell", "url")


def _figure(figure):
    """A checked figure as the page shows it: its value, edition and cell; its snapshot ID stays in the store."""
    return {key: figure.get(key) for key in FIGURE_FIELDS}


def _kind(run, claims):
    if claims:
        return "answer"
    if run.outcome == "citation_failure":
        return "citation_failure"
    if run.outcome == "insufficient_evidence":
        return "refusal"
    if run.outcome == "out_of_scope":
        return "out_of_scope"
    if run.outcome == "needs_detail":
        return "clarify"
    # A declined question, an empty index and the like: the run's own text says why.
    return "declined"


def _publishers(run):
    """Publisher name by passage ref, from the passages the run was shown."""
    return {ref: PUBLISHERS.get(passage.get("source_id"), passage.get("source_id"))
            for ref, passage in run.passages().items()}


def _citation(citation, source, publishers):
    ref = citation["ref"]
    # An expansion (P1.4-context) is a reading of a shown passage, so it takes that passage's publisher.
    parsed = refs.parse(ref)
    publisher = publishers.get(ref) or (publishers.get(parsed.passage_ref) if parsed else None)
    return {"ref": ref, "quote": citation["quote"], "title": source.get("title"), "date": source.get("date"),
            "url": source.get("url"), "publisher": publisher}


def cited_passage(entry, ref: str, publishers: frozenset[str] | None, reader) -> dict | None:
    """What the citation viewer shows of a passage the answer cited: the text the run saved for that ref (a
    `-context` or `-cells` reading as it was read), screened like model evidence, with its source. None when the entry
    is not a finished cited answer citing the ref, the run did not save the ref's text, or the passage's publisher is
    not one of the index's `publishers` (None: all). A cited table-row passage also carries its whole table's rows,
    read through `reader` (a scripts.retrieval.reader.Reader) and screened the same way."""
    cited = entry.run.cited_answer() if entry and entry.status == "finished" else None
    if not cited or not any(c["ref"] == ref for claim in cited.claims for c in claim["citations"]):
        return None
    passage = entry.run.passages().get(ref)
    if passage is None or not serves(publishers, passage.get("source_id")):
        return None
    # The same screen as evidence sent to a model: personal details masked, an instruction-like paragraph left out,
    # and a passage that is nothing but one refused.
    screened = evidence_for_model(passage)
    if screened is None:
        return None
    source = cited.sources.get(ref, {})
    # An expansion takes its own saved record's publisher, which it copies from the passage it was read from.
    view = {"text": screened["text"], "title": source.get("title"), "date": source.get("date"),
            "url": source.get("url"), "publisher": PUBLISHERS.get(passage.get("source_id"), passage.get("source_id"))}
    table = whole_table(reader, ref) if passage.get("evidence_type") == "pdf_table" else None
    return {**view, "table": table} if table else view


def whole_table(reader, ref: str) -> list[str] | None:
    """The screened rows of the table a cited table-row passage belongs to, one string per row; None when it cannot
    be read (no archive, a changed snapshot) or fails the screen. A cited -table reading already is the whole table."""
    parsed = refs.parse(ref)
    if parsed is None or parsed.expansion:
        return None
    try:
        table = reader.table(ref)
    except (ValueError, OSError, sqlite3.Error):
        # The table is extra context: the cited row still shows when the archive cannot give its table.
        return None
    screened = evidence_for_model({"text": table["text"]})
    return screened["text"].split("\n") if screened else None


def shared_view(entry) -> dict | None:
    """A run-store entry's answer if it can be shared, else None: only a finished, cited answer is shared."""
    if entry is None or entry.status != "finished":
        return None
    view = answer_view(entry.run)
    return view if view["kind"] == "answer" else None


# Publishers that no site has ever shown. A run saved before runs recorded their publishers could read all the others.
NEVER_PUBLIC = frozenset({"boe"})


def may_show(run: SavedRun, withheld: frozenset[str], served: frozenset[str] | None = None) -> bool:
    """Whether a saved run's answer may be shown while these publishers' text is withheld, and once a publisher it could
    read is no longer among those the index serves (`served`, None: all of them): only if its record shows that the run
    was given none of that text, cited or not. Any text it was given can be in its words, its gap or its refusal."""
    passages = run.passages()
    if any(passage.get("source_id") and not serves(served, passage["source_id"]) for passage in passages.values()):
        return False
    readable = frozenset(PUBLISHERS) - NEVER_PUBLIC if run.publishers is None else frozenset(run.publishers)
    removed = frozenset() if served is None else readable - served
    if not withheld and not removed:
        return True
    if run.retry_hint and (removed or not withheld <= set(run.withheld or ())):
        return False  # the hint may repeat what the investigator looked up, which the run does not record
    if run.model_contexts is None:
        return False
    cited = run.cited_answer()
    given = {ref for call in run.model_contexts.values() for ref in call["ordered_evidence"]}
    given |= {c["ref"] for claim in (cited.claims if cited else ()) for c in claim["citations"]}
    return given <= passages.keys() and not any(is_withheld(p, withheld | removed) for p in passages.values())


LISTABLE_VERDICTS = ("in_scope", "needs_detail")


def listable(entry) -> bool:
    """Whether an answer may appear in the public list of shared answers (its link works either way): a cited
    answer whose question passed the scope check and lost nothing to the personal-data screen."""
    if shared_view(entry) is None:
        return False
    # A failed or late check lets a run answer, but only a check that ran and passed lets its question be published.
    # needs_detail is in scope too: the visitor chose to have it answered without the detail.
    if (entry.run.scope_check or {}).get("verdict") not in LISTABLE_VERDICTS:
        return False
    # The list shows the question and the visitor's reply to a clarifying question; both are stored redacted.
    return not any(was_redacted(text) for text in (entry.run.question, entry.run.detail_reply or ""))
