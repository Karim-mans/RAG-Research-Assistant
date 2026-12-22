"""The checks a new public index must pass before the daily run serves it. Any failure stops the switch.

1. passage_count: it holds at least as many passages as the index being served;
2. existing_passages: every passage of the served index is still there, under the same ID, with the same text
   (passage IDs are citations, so one that vanishes or changes breaks saved answers and the benchmark). The text
   compared is what an answer can quote: a document summary added to the heading later, as when a summary skipped
   one day is written the next, changes no citation, and blocking it would block every run after;
3. sanity_searches: each search in sanity_searches.json finds a passage of its publisher. There is one per public
   publisher, but for those the registry marks "searched": false, whose files never become passages. A public publisher with
   no passages in either index yet (a source added to the registry but not collected, such as boe_database before
   its first collection) is listed as not collected instead of blocking every run; once it is served, its search
   must find something;
4. excluded_publishers: no passage belongs to a publisher the source registry keeps out of the public index.

They read the corpus and the keyword index only, so they cost nothing. The bundle step then checks that the Chroma
collection holds exactly the corpus's passages, so a vector cannot bring back what these checks keep out. The same step of the
daily run then samples the vector search (`vector_search.py`).
"""

from contextlib import closing
import hashlib
import json
from pathlib import Path

import bm25s

from scripts.retrieval.corpus import open_corpus
from scripts.indexing.summaries import split_summary
from scripts.retrieval.keyword import TOKEN_OPTIONS, keyword_hits, open_keyword_index
from scripts.sources.registry import REGISTRY, public_publishers

CHECKS = ("passage_count", "existing_passages", "sanity_searches", "excluded_publishers")
# A small fixed list, one search per public publisher that is searched; the tests run it too. Kept beside this module, not under
# tests/, because the server's image holds no tests.
SANITY_SEARCHES = Path(__file__).with_name("sanity_searches.json")


# Beside the bundles while the archive is one put back from a copy (deploy/aws/server/restore-archive.sh) and no index
# built from it has been served yet.
RESTORED = "archive-restored"


class CheckFailed(Exception):
    """A new index failed a check, named in `check`; the index being served keeps serving."""

    def __init__(self, check, message):
        super().__init__(f"{check}: {message}")
        self.check = check


def sanity_searches(path=SANITY_SEARCHES):
    return json.loads(Path(path).read_text())


def check_index(new, served_corpus, *, registry=REGISTRY, searches=None, restored=False, unread=()):
    """Run the checks on new (a `bundle.Index`; only its corpus and keyword index are read) in order and return what each found; raise CheckFailed at the first that fails.

    served_corpus is the corpus of the index being served, or None before the first index is served, when there is
    nothing to compare with.

    restored: the archive was put back from a copy since the served index was built (RESTORED). What was collected
    again then has other snapshot numbers, so a served passage counts as kept when its document still holds its text.
    One that is gone all the same (a text its publisher has since replaced) is counted, not refused, unless a source
    could not be read tonight (`unread`): then it may only be waiting to be collected again.
    """
    searches = sanity_searches() if searches is None else searches
    with closing(open_corpus(new.corpus)) as db:
        texts = _citable_texts(db)
        publishers = _publishers(db)
    served, served_publishers = None, set()
    if served_corpus is not None:
        with closing(open_corpus(served_corpus)) as db:
            served = _citable_texts(db)
            served_publishers = _publishers(db)
    kept = {"restored_archive": _kept_after_restore(texts, served, unread)} if restored and served is not None else \
        {"passage_count": _passage_count(texts, served), "existing_passages": _existing_passages(texts, served)}
    return {**kept,
            "sanity_searches": _sanity_searches(new.keywords, searches, public_publishers(registry),
                                                publishers | served_publishers),
            "excluded_publishers": _excluded_publishers(publishers, registry)}


def _citable_texts(db):
    """A digest of each passage's text without its summary line, by passage ID."""
    return {key: hashlib.sha256(split_summary(text)[0].encode()).hexdigest()
            for key, text in db.execute("SELECT id, text FROM passages")}


def _publishers(db):
    """Every publisher named by a passage or by a release it belongs to."""
    rows = db.execute("""SELECT json_extract(metadata, '$.source_id') FROM passages
                         UNION SELECT r.source_id FROM passages JOIN releases r USING(snapshot_id)""")
    return {row[0] for row in rows}


def _passage_count(texts, served):
    if served is None:
        return {"passages": len(texts), "served": None}
    if len(texts) < len(served):
        raise CheckFailed("passage_count", f"the new index holds {len(texts):,} passages and the served one "
                                           f"{len(served):,}.")
    return {"passages": len(texts), "served": len(served)}


def _existing_passages(texts, served):
    if served is None:
        return {"compared": 0}
    missing = sorted(key for key in served if key not in texts)
    if missing:
        raise CheckFailed("existing_passages", f"{len(missing):,} passages of the served index are missing, "
                                               f"such as {', '.join(missing[:3])}.")
    changed = sorted(key for key, digest in served.items() if texts[key] != digest)
    if changed:
        raise CheckFailed("existing_passages", f"{len(changed):,} passages of the served index have different "
                                               f"text, such as {', '.join(changed[:3])}.")
    return {"compared": len(served)}


def _kept_after_restore(texts, served, unread):
    def document(key):  # a passage ID is <document>:<snapshot>:<content hash>:<position>
        return key.rsplit(":", 3)[0]

    held = {(document(key), digest) for key, digest in texts.items()}
    gone = sorted(key for key, digest in served.items() if (document(key), digest) not in held)
    if gone and unread:
        raise CheckFailed("existing_passages", f"the archive was restored, and {len(gone):,} passages of the served "
                          f"index have not been collected again, such as {', '.join(gone[:3])}. The index is replaced "
                          f"once every source can be read; tonight {', '.join(unread)} could not.")
    return {"passages": len(texts), "served": len(served), "gone": len(gone)}


def _sanity_searches(keywords, searches, public, present):
    """Each search, keyword-only, among its publisher's passages. A publisher not public is skipped: whether it is
    absent is the excluded-publisher check's business. A public publisher in neither index (present) is not
    collected yet and is listed instead of searched."""
    found, skipped, not_collected = {}, [], []
    with open_keyword_index(keywords) as (model, db):
        for search in searches:
            publisher, query = search["publisher"], search["query"]
            if publisher not in public:
                skipped.append(publisher)
                continue
            if publisher not in present:
                not_collected.append(publisher)
                continue
            snapshots = [row[0] for row in db.execute("SELECT snapshot_id FROM releases WHERE source_id=?",
                                                      (publisher,))]
            tokens = bm25s.tokenize([query], return_ids=False, **TOKEN_OPTIONS)[0]
            hits = keyword_hits(model, db, tokens, 3, snapshots)
            if not hits:
                raise CheckFailed("sanity_searches", f"the search {query!r} finds no passage of {publisher}.")
            found[publisher] = hits[0].id
    return {"top_passage": found, "skipped": skipped, "not_collected": not_collected}


def _excluded_publishers(publishers, registry):
    excluded = sorted(str(source) for source in publishers - public_publishers(registry))
    if excluded:
        raise CheckFailed("excluded_publishers", f"the new index holds passages of {', '.join(excluded)}, which the "
                                                 "source registry keeps out of the public index.")
    return {"publishers": sorted(publishers)}
