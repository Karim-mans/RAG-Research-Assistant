"""Check that vector search reaches the passages of a new public index, before the daily run serves it.

Chroma's vector index is approximate: a stored vector can be impossible to reach by search, and a few old ones are
(docs/indexing.md). So a sample is searched for by its own vectors, and only passages newly lost count: those the
served index finds, or does not hold. Three stop the switch. One or two widen the sample: the switch then stops only
if three are lost and they are as large a share as three of SAMPLE, since a night that adds thousands of passages
loses a few to the approximation alone; otherwise the index is served and an alert sent. Passages the served index
misses as well are recorded and block nothing.
"""

from contextlib import closing
from itertools import batched, chain, zip_longest
import json
from pathlib import Path
import random
import sqlite3

import chromadb

from scripts.deploy.bundle import FOUND_WITHIN
from scripts.indexing.chroma_store import readable

from .checks import CheckFailed

SAMPLE = 256  # new or changed passages, and as many old ones
WIDER_SAMPLE = 1024  # more of each, when the first sample lost one or two
BLOCKING = 3
# One passage behind each question of the development benchmark that the public index can answer. Kept here because
# the server's image does not hold evals/benchmarks.
BENCHMARK_PASSAGES = Path(__file__).with_name("benchmark_passages.json")


def check_vector_search(new, served, *, seed):
    """Search new (a `bundle.Index`) for a sample of its passages; served is the index being served, or None.

    Returns what was found and, if passages were lost but not enough to stop the switch, a sentence for the alert;
    otherwise raises CheckFailed. seed picks the sample, so each run tests other old passages.
    """
    changed, old = _changed_and_old(new.corpus, served.corpus if served else None)
    benchmark = [key for key in json.loads(BENCHMARK_PASSAGES.read_text()) if key in old]
    rng = random.Random(seed)
    changed, old = _publishers_in_turn(changed, rng), rng.sample(sorted(old), len(old))

    sample = {*changed[:SAMPLE], *old[:SAMPLE], *benchmark}
    lost, already_lost = _newly_and_already_lost(new, served, sample)
    stop = len(lost) >= BLOCKING
    if lost and not stop:
        wider = {*changed[SAMPLE:SAMPLE + WIDER_SAMPLE], *old[SAMPLE:SAMPLE + WIDER_SAMPLE]} - sample
        more_lost, more_already_lost = _newly_and_already_lost(new, served, wider)
        sample, lost, already_lost = sample | wider, lost + more_lost, already_lost + more_already_lost
        stop = stops_the_switch(len(lost), len(sample))
    found = {"tested": len(sample), "benchmark": len(benchmark), "lost": lost, "already_lost": already_lost}
    if not lost:
        return found, None
    message = (f"vector search no longer reaches {len(lost):,} of {len(sample):,} passages tested: "
               f"{', '.join(lost[:20])}. Keyword search still finds them. No sure repair is known (docs/indexing.md).")
    if stop:
        raise CheckFailed("vector_search", message)
    return found, message


def stops_the_switch(lost, tested):
    """The rule for a widened sample: three lost, and at least the share that three of a first sample would be."""
    return lost >= BLOCKING and lost * SAMPLE >= BLOCKING * tested


def _changed_and_old(corpus, served):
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


def _publishers_in_turn(passages, rng):
    """The passage IDs in random order, taking one of each publisher in turn, so a small sample holds them all."""
    publishers = {}
    for key in rng.sample(sorted(passages), len(passages)):
        publishers.setdefault(passages[key], []).append(key)
    return [key for key in chain.from_iterable(zip_longest(*publishers.values())) if key is not None]


def _newly_and_already_lost(new, served, ids):
    """The passages search misses in the new index alone, and those it misses in the served one too. One index is
    open at a time: the server cannot hold two."""
    missed = _missed(new, ids)
    already_lost = _missed(served, missed) if served else []
    return [key for key in missed if key not in already_lost], already_lost


def _missed(index, ids):
    """The passages an index holds whose own vector, searched for, brings back nothing at its place."""
    if not ids:
        return []
    missed = []
    with closing(chromadb.PersistentClient(path=str(readable(index.chroma_dir, index.collection)))) as client:
        collection = client.get_collection(index.collection)
        for batch in batched(sorted(ids), 128):
            rows = collection.get(ids=list(batch), include=["embeddings"])
            if not rows["ids"]:
                continue
            nearest = collection.query(query_embeddings=rows["embeddings"], n_results=1, include=["distances"])
            missed += [key for key, distances in zip(rows["ids"], nearest["distances"], strict=True)
                       if not distances or distances[0] > FOUND_WITHIN]
    return missed
