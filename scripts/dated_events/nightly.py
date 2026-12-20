"""The nightly list of dated events, kept beside the archive for the dashboard and never in a served bundle."""

from contextlib import closing
from datetime import UTC, datetime
import json
from pathlib import Path

from scripts.retrieval.corpus import open_corpus

from .candidates import find_candidates
from .review import read_reviewed, waiting

FILE_NAME = "dated-event-candidates.json"


def waiting_events(archive):
    """The events in the last list that Karim has not answered, and when it was made (None before the first one)."""
    path = Path(archive).with_name(FILE_NAME)
    if not path.is_file():
        return {"listed_at": None, "waiting": []}
    listed = json.loads(path.read_text(encoding="utf-8"))
    return {"listed_at": listed["listed_at"], "waiting": waiting(listed["candidates"], read_reviewed())}


def list_candidates(archive, corpus_file):
    """Find the events in tonight's corpus, replace the list in a single rename and return its counts."""
    with closing(open_corpus(archive)) as db, closing(open_corpus(corpus_file)) as corpus:
        found = find_candidates(db, corpus)
    path = Path(archive).with_name(FILE_NAME)
    partial = path.with_name(f".{FILE_NAME}.partial")
    try:
        partial.write_text(json.dumps({"listed_at": datetime.now(UTC).isoformat(timespec="seconds"), **found},
                                      ensure_ascii=False), encoding="utf-8")
        partial.replace(path)
    finally:
        partial.unlink(missing_ok=True)
    return {"candidates": len(found["candidates"]), "waiting": len(waiting(found["candidates"], read_reviewed())),
            "unverified": found["unverified"]}
