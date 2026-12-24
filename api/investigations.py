"""When an investigation of a forecast change can be answered from one already saved.

A saved explanation is reused while its inputs are unchanged: the change, the cutoff, the answer model, the prompt
version, and the documents its searches could read up to the cutoff from the publishers they named. A new index bundle
alone changes none of these; a document published after the cutoff, or a copy changed after it, cannot change the set,
while a document published before it but collected since does.
"""

from dataclasses import astuple, dataclass
from hashlib import sha256
from functools import lru_cache
import json
import logging
import os

from scripts.forecasts import investigation
from scripts.rag_assistant.research_agent.utils import figures, prompts
from scripts.rag_assistant.research_agent.utils.models import ANSWER_MODEL
from scripts.rag_assistant.research_agent.utils.nodes import CUT_SHORT
from scripts.retrieval.corpus import SearchFilters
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


def run_options(investigation):
    """What run_question is given besides the question: searches stop at the cutoff, which is also the day the run
    takes as today, and the two checked figures are handed in."""
    return {"filters": SearchFilters(published_through=investigation.cutoff), "as_of": investigation.cutoff,
            "figures": list(investigation.figures)}


def answer_model():
    """The model an investigation run now would answer with (run_question's own choice)."""
    return os.getenv("RAG_ANSWER_MODEL") or ANSWER_MODEL


def prompt_version():
    """A digest of every text an investigation's answer depends on: the agent's instructions, the checked figures' note,
    the prepared question's wording and the labels its claims carry. Editing any of them changes it."""
    texts = [prompts.INSTRUCTIONS, prompts.AS_OF_NOTE, prompts.LATEST_NOTE, figures.NOTE, investigation.CUTOFF,
             *investigation.QUESTIONS.values(), figures.FIGURES_ONLY, figures.THIS_OUTLOOK, figures.OTHER_SOURCES]
    return sha256(json.dumps(texts).encode()).hexdigest()[:16]


def searched_publishers(run):
    """The publishers a saved run's searches named, sorted; None when any search named none (it searched them all)
    or the run did not record its searches."""
    if run.searches is None:
        return None
    named = [log.get("source_id") for log in run.searches.values()]
    return None if None in named else sorted(set(named))


def document_set(index, cutoff, publishers):
    """A digest of the documents a search up to the cutoff reads from these publishers (None: all) in this index, each
    by its snapshot, which changes with its content; None when the index has no passage catalog to read.

    Remembered per catalog (by its generation, size and modification time), served publishers, cutoff and publishers: a reused
    explanation is then a lookup, not a scan of every release. Only short digests are kept."""
    if not index.keywords.is_file():
        return None
    generation = index.keywords.read_text().strip()
    catalog = index.keywords.parent / generation / "passages.sqlite3"
    return _document_set(index.keywords, (generation, *file_stamp(catalog)), index.publishers, cutoff,
                         None if publishers is None else tuple(publishers))


def file_stamp(path):
    """A SQLite file's size and modification time with its write-ahead log's, which change when it is written."""
    wal = path.with_name(path.name + "-wal")
    return tuple((s.st_size, s.st_mtime_ns) for s in (path.stat(), *([wal.stat()] if wal.exists() else [])))


@lru_cache(maxsize=256)
def _document_set(keywords, _stamp, served, cutoff, publishers):
    with open_catalog(keywords) as (_, db):
        read = set(SearchFilters(published_through=cutoff).snapshot_ids(db))
        rows = db.execute("SELECT source_id, snapshot_id FROM releases ORDER BY source_id, snapshot_id").fetchall()
    kept = [f"{source}:{snapshot}" for source, snapshot in rows
            if snapshot in read and serves(served, source) and (publishers is None or source in publishers)]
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
        if answer_view(run)["kind"] not in REUSABLE or CUT_SHORT in (run.trace or ()) or run.withheld:
            # A draft cut short by a failed call is not what these inputs would give, nor is one made without EIA's text.
            return
        publishers = searched_publishers(run)
        documents = document_set(index, inputs.cutoff, publishers)
        if documents:
            store.save_explanation(ask_id, inputs.row(), publishers, documents)
    except Exception as error:
        logger.error("Keeping investigation %s for reuse failed: %s", ask_id, type(error).__name__)
