"""Check that vector search reaches the passages of a new public index, before the daily run serves it.

Chroma's vector index is approximate: a stored vector can be impossible to reach by search, and a few old ones are
(docs/indexing.md). So a sample is searched for by its own vectors, and only passages newly lost count: those the
served index finds, or does not hold with the same text. One or two lost passages send an alert after a wider sample
has been searched; three stop the switch. Passages the served index misses as well are recorded and block nothing.
"""

from contextlib import closing
from itertools import batched, chain, zip_longest
import json
from pathlib import Path
import random
import sqlite3

import chromadb

from .checks import CheckFailed

SAMPLE = 256  # new or changed passages, and as many old ones
WIDER_SAMPLE = 1024  # of each, when the first sample lost one or two
BLOCKING = 3
FOUND_WITHIN = 1e-4  # the distance a vector may be from itself, as in the bundle's check
# One passage behind each question of the development benchmark that the public index can answer. Kept here because
# the server's image does not hold evals/benchmarks.
BENCHMARK_PASSAGES = Path(__file__).with_name("benchmark_passages.json")


def check_vector_search(new, served, *, seed):
    """Search new (a `bundle.Index`) for a sample of its passages; served is the index being served, or None.

    Returns what was found and, if one or two passages were lost, a sentence for the alert; raises CheckFailed at
    three. seed picks the sample, so each run tests other old passages.
    """
    changed, old = _passages(new.corpus, served and served.corpus)
    benchmark = [key for key in json.loads(BENCHMARK_PASSAGES.read_text()) if key in old]
    rng = random.Random(seed)
    changed, old = _mixed(changed, rng), rng.sample(sorted(old), len(old))

    lost, shared = _lost(new, served, {*changed[:SAMPLE], *old[:SAMPLE], *benchmark}, set(old))
    tested = len({*changed[:SAMPLE], *old[:SAMPLE], *benchmark})
    if 0 < len(lost) < BLOCKING:
        wider = {*changed[SAMPLE:SAMPLE + WIDER_SAMPLE], *old[SAMPLE:SAMPLE + WIDER_SAMPLE]} - set(benchmark)
        more_lost, more_shared = _lost(new, served, wider, set(old))
        lost, shared, tested = lost + more_lost, shared + more_shared, tested + len(wider)
    if not lost:
        return {"tested": tested, "lost": [], "already_lost": shared}, None
    message = f"vector search no longer reaches {len(lost):,} of {tested:,} passages tested: {', '.join(lost[:5])}."
    if len(lost) >= BLOCKING:
        raise CheckFailed("vector_search", message)
    return {"tested": tested, "lost": lost, "already_lost": shared}, message


def _passages(corpus, served):
    """The passages that are new or whose text changed since the served corpus, as {ID: publisher}, and the others'
    IDs. Compared with what is served, not with the last build, so a refused night's passages are tested again."""
    with closing(sqlite3.connect(corpus)) as db:
        if served is None:
            db.execute("CREATE TEMP TABLE before(id TEXT PRIMARY KEY, text TEXT)")
        else:
            db.execute("ATTACH ? AS served", (str(served),))
            db.execute("CREATE TEMP VIEW before AS SELECT id, text FROM served.passages")
        changed, old = {}, set()
        for key, publisher, same in db.execute("""
                SELECT p.id, json_extract(p.metadata, '$.source_id'), p.text IS b.text
                FROM main.passages p LEFT JOIN before b ON b.id = p.id"""):
            if same:
                old.add(key)
            else:
                changed[key] = publisher
    return changed, old


def _mixed(passages, rng):
    """The passage IDs in random order, taking one of each publisher in turn, so a small sample holds them all."""
    publishers = {}
    for key in rng.sample(sorted(passages), len(passages)):
        publishers.setdefault(passages[key], []).append(key)
    return [key for key in chain.from_iterable(zip_longest(*publishers.values())) if key is not None]


def _lost(new, served, ids, old):
    """The passages search misses in the new index only, and those it misses in the served one too. One index is open
    at a time: the server cannot hold two."""
    missed = _missed(new, ids)
    shared = _missed(served, [key for key in missed if key in old]) if served else []
    return [key for key in missed if key not in shared], shared


def _missed(index, ids):
    """The passages whose own vector, searched for, brings back nothing at its place."""
    if not ids:
        return []
    missed = []
    with closing(chromadb.PersistentClient(path=str(index.chroma_dir))) as client:
        collection = client.get_collection(index.collection)
        for batch in batched(sorted(ids), 128):
            rows = collection.get(ids=list(batch), include=["embeddings"])
            nearest = collection.query(query_embeddings=rows["embeddings"], n_results=1, include=["distances"])
            missed += [key for key, distances in zip(rows["ids"], nearest["distances"], strict=True)
                       if not distances or distances[0] > FOUND_WITHIN]
    return missed
