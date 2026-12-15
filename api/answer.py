"""What the page shows of a saved run: its claims with their citations, its evidence gap, or why there is no answer.

Only the verified answer leaves the API. The run's evidence, prompts and model calls stay in the run store.
"""

from scripts.rag_assistant.research_agent.utils.citations import INSUFFICIENT
from scripts.rag_assistant.research_agent.utils.question_checks import OUT_OF_SCOPE
from scripts.rag_assistant.research_agent.utils.saved_run import SavedRun
from scripts.retrieval import refs
from scripts.retrieval.index import serves
from scripts.security_patterns import evidence_for_model, was_redacted
from scripts.sources.publishers import PUBLISHERS


def answer_view(run: SavedRun) -> dict:
    """The page's answer. `kind` is answer, refusal, citation_failure, out_of_scope, declined or clarify; only an
    answer has claims. A clarify run carries the fixed clarifying question as its message and the kind of detail it
    asks for; a run that answered with the visitor's reply carries it as detail_reply."""
    cited = run.cited_answer()
    claims = cited.claims if cited else []
    view = {"run_id": run.run_id, "question": run.question, "kind": _kind(run, claims),
            "claims": [], "gap": cited.gap if cited else None, "message": None,
            "detail_kind": run.detail_kind, "detail_reply": run.detail_reply}
    if view["kind"] != "answer":
        # A refusal's text may end with its gap line, which the page shows on its own.
        # Refusals and out-of-scope replies have one fixed message; a declined run's own text says why, and a
        # clarify run's text is its fixed clarifying question.
        view["message"] = {"refusal": INSUFFICIENT, "out_of_scope": OUT_OF_SCOPE}.get(view["kind"], run.actual_answer)
        return view
    publishers = _publishers(run)
    view["claims"] = [{"statement": claim["statement"],
                       "citations": [_citation(c, cited.sources.get(c["ref"], {}), publishers)
                                     for c in claim["citations"]]}
                      for claim in claims]
    return view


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


def cited_passage(entry, ref: str, publishers: frozenset[str] | None) -> dict | None:
    """What the citation viewer shows of a passage the answer cited: the text the run saved for that ref (a
    `-context` or `-cells` reading as it was read), screened like model evidence, with its source and the quotes the
    answer took from it. None when the entry has no shared answer, that answer does not cite the ref, or the passage's
    publisher is not one of the index's `publishers` (None: all)."""
    view = shared_view(entry)
    cited = entry.run.cited_answer() if view else None
    quotes = [c["quote"] for claim in (cited.claims if cited else []) for c in claim["citations"] if c["ref"] == ref]
    if not quotes:
        return None
    # The same screen as evidence sent to a model: personal details masked, an instruction-like paragraph left out,
    # and a passage that is nothing but one refused.
    passage = entry.run.passages()[ref]
    if not serves(publishers, passage.get("source_id")):
        return None
    screened = evidence_for_model(passage)
    if screened is None:
        return None
    citation = _citation({"ref": ref, "quote": quotes[0]}, cited.sources.get(ref, {}), _publishers(entry.run))
    return {"text": screened["text"], "quotes": quotes,
            **{key: citation[key] for key in ("title", "date", "url", "publisher")}}


def shared_view(entry) -> dict | None:
    """A run-store entry's answer if it can be shared, else None: only a finished, cited answer is shared."""
    if entry is None or entry.status != "finished":
        return None
    view = answer_view(entry.run)
    return view if view["kind"] == "answer" else None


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
