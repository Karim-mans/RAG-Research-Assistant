"""When an investigation of a forecast change can be answered from one already saved.

A saved explanation is reused while its inputs are unchanged: the change, the cutoff, the answer model, the prompt
version, and the documents published on or before the cutoff by the publishers its searches named. A new index bundle
alone changes none of these; a document published after the cutoff cannot change the set, while one published before
it but collected since (or a changed copy of one) does.
"""

from dataclasses import astuple, dataclass
from hashlib import sha256
import json
import logging
import os

from scripts.forecasts import investigation
from scripts.rag_assistant.research_agent.utils import figures, prompts
from scripts.rag_assistant.research_agent.utils.models import ANSWER_MODEL
from scripts.retrieval.index import serves
from scripts.retrieval.keyword import open_catalog

from .answer import answer_view

logger = logging.getLogger(__name__)

# A cited answer, or a refusal saying what the archive lacks, is worth reusing; a citation failure is not.
REUSABLE = ("answer", "refusal")


@dataclass(frozen=True)
class ReuseInputs:
    """What decides an investigation's answer, apart from the documents: two runs with the same inputs and the same
    documents give the same explanation."""
    change: str  # the change's key and its two figures with their cells, so a re-read cell is a new change
    cutoff: str
    model: str
    prompt_version: str

    def row(self):
        return astuple(self)


def current_inputs(investigation):
    """The inputs an investigation run now would have."""
    figures = json.dumps([astuple(f) for f in investigation.figures])
    change = f"{investigation.change.key}:{sha256(figures.encode()).hexdigest()[:16]}"
    return ReuseInputs(change, investigation.cutoff, answer_model(), prompt_version())


def answer_model():
    """The model an investigation run now would answer with (run_question's own choice)."""
    return os.getenv("RAG_ANSWER_MODEL") or ANSWER_MODEL


def prompt_version():
    """A digest of every prompt text an investigation's answer depends on: the agent's instructions, the checked
    figures' note and the prepared question's wording. Editing any of them changes it."""
    texts = [prompts.INSTRUCTIONS, prompts.AS_OF_NOTE, prompts.LATEST_NOTE, figures.NOTE, investigation.CUTOFF,
             *investigation.QUESTIONS.values()]
    return sha256(json.dumps(texts).encode()).hexdigest()[:16]


def searched_publishers(run):
    """The publishers a saved run's searches named, sorted; None when any search named none (it searched them all)
    or the run did not record its searches."""
    if run.searches is None:
        return None
    named = [log.get("source_id") for log in run.searches.values()]
    return None if None in named else sorted(set(named))


def document_set(index, cutoff, publishers):
    """A digest of the documents the index serves from these publishers (None: all) published on or before the cutoff,
    each by its snapshot, which changes with its content; None when the index has no passage catalog to read."""
    if not index.keywords.is_file():
        return None
    with open_catalog(index.keywords) as (_, db):
        rows = db.execute("SELECT source_id, snapshot_id FROM releases WHERE published_on <= ? "
                          "ORDER BY source_id, snapshot_id", (cutoff,)).fetchall()
    kept = [f"{source}:{snapshot}" for source, snapshot in rows
            if serves(index.publishers, source) and (publishers is None or source in publishers)]
    return sha256("\n".join(kept).encode()).hexdigest()


def saved_explanation(store, index, inputs):
    """The ask ID of the newest saved explanation with these inputs whose documents are still the same, or None."""
    documents = {}
    for ask_id, publishers, saved in store.explanations(inputs.row()):
        key = None if publishers is None else tuple(publishers)
        if key not in documents:
            documents[key] = document_set(index, inputs.cutoff, publishers)
        if documents[key] == saved:
            return ask_id
    return None


def keep_explanation(store, index, ask_id, run, inputs):
    """Save a finished investigation for reuse, if its answer is worth reusing. A failure here costs only the reuse:
    it is logged, and the visitor's answer is stored as usual."""
    try:
        if answer_view(run)["kind"] not in REUSABLE:
            return
        publishers = searched_publishers(run)
        documents = document_set(index, inputs.cutoff, publishers)
        if documents:
            store.save_explanation(ask_id, inputs.row(), publishers, documents)
    except Exception as error:
        logger.error("Keeping investigation %s for reuse failed: %s", ask_id, type(error).__name__)
