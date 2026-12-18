"""Build the public index: the full index without the publishers whose text may not go on a public site.

Which publishers are allowed is read from the source registry (`scripts.sources.registry.public_publishers`), as
the AWS index bundle also reads it: a publisher without a licence, a credit line and `"public_index": true` is left
out. Nothing is re-exported or re-embedded: the public corpus is the full corpus minus those passages (same IDs,
same bytes), and the public collection's vectors are copied from the full collection by passage ID.
"""

from contextlib import closing
from itertools import batched
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

from filelock import FileLock
import numpy as np

from scripts.retrieval.corpus import open_corpus
from scripts.retrieval.keyword import build_keyword_index


def public_corpus(full: Path, destination: Path, allowed: set[str]) -> dict:
    """Copy the full corpus without the passages of publishers that are not allowed.

    Kept rows are copied as they are, so IDs, text and metadata are byte-identical; only their positions are
    renumbered from 0, because the keyword index maps its results back to passages by position.
    """
    with FileLock(str(destination) + ".lock"), TemporaryDirectory(dir=destination.parent) as tmp:
        staged = Path(tmp) / destination.name
        with closing(open_corpus(full)) as source, closing(sqlite3.connect(staged)) as db:
            source.backup(db)
        with closing(sqlite3.connect(staged)) as db:
            with db:
                db.execute("CREATE TEMP TABLE allowed(source_id TEXT PRIMARY KEY)")
                db.executemany("INSERT INTO allowed VALUES(?)", ((source,) for source in allowed))
                # Each passage's own publisher decides, so a passage cannot slip through a missing release row.
                left_out = db.execute("""DELETE FROM passages WHERE coalesce(json_extract(metadata, '$.source_id'), '')
                                         NOT IN (SELECT source_id FROM allowed)""").rowcount
                db.execute("""DELETE FROM releases WHERE coalesce(source_id, '') NOT IN (SELECT source_id FROM allowed)
                              OR snapshot_id NOT IN (SELECT snapshot_id FROM passages)""")
                db.execute("CREATE TEMP TABLE renumbered(old INTEGER PRIMARY KEY, new INTEGER NOT NULL)")
                db.execute("""INSERT INTO renumbered
                              SELECT position, ROW_NUMBER() OVER (ORDER BY position) - 1 FROM passages""")
                # Two steps through negative numbers, so no new position collides with a row not yet moved.
                db.execute("UPDATE passages SET position = -1 - (SELECT new FROM renumbered WHERE old = position)")
                db.execute("UPDATE passages SET position = -1 - position")
                kept = db.execute("SELECT COUNT(*) FROM passages").fetchone()[0]
            db.execute("VACUUM")
        staged.replace(destination)
    return {"kept": kept, "left_out": left_out}


def copy_vectors(full, public, ids: list[str], batch_size=1000):
    """Copy each passage's stored vector, text and metadata from the full collection: nothing is embedded again.

    A passage left over from an earlier build that is no longer wanted is removed. A passage the public collection
    already holds exactly as the full collection does is not written again: rewriting unchanged vectors every night
    makes Chroma replay updates to existing vectors alongside inserts of new ones, and that replay can leave a new
    vector unreachable by search (the bundle check's "does not find a stored vector"). New passages, re-embedded
    vectors and changed text or metadata are still written.
    """
    wanted = set(ids)
    stale = [key for key in public.get(include=[])["ids"] if key not in wanted]
    for batch in batched(stale, batch_size):
        public.delete(ids=list(batch))
    written = 0
    for batch in batched(ids, batch_size):
        rows = full.get(ids=list(batch), include=["embeddings", "documents", "metadatas"])
        if len(rows["ids"]) != len(batch):
            missing = sorted(set(batch) - set(rows["ids"]))
            raise ValueError(f"{len(missing)} passages have no vector in the full collection, such as {missing[0]}.")
        held = public.get(ids=list(batch), include=["embeddings", "documents", "metadatas"])
        held = {key: (vector, text, meta) for key, vector, text, meta in
                zip(held["ids"], held["embeddings"], held["documents"], held["metadatas"], strict=True)}
        changed = [i for i, key in enumerate(rows["ids"]) if not _same(held.get(key), rows, i)]
        if changed:
            public.upsert(ids=[rows["ids"][i] for i in changed],
                          embeddings=[rows["embeddings"][i] for i in changed],
                          documents=[rows["documents"][i] for i in changed],
                          metadatas=[rows["metadatas"][i] for i in changed])
            written += len(changed)
    return written


def _same(held, rows, i):
    """Whether the public collection already holds row i of the full collection exactly: vector, text, metadata."""
    if held is None:
        return False
    vector, text, meta = held
    # Chroma's cosine store rescales a vector on insert, so a copy may differ from the full collection's in the last
    # float32 bit; a re-embedded passage differs by far more.
    return text == rows["documents"][i] and meta == rows["metadatas"][i] and \
        np.allclose(vector, rows["embeddings"][i], rtol=0, atol=1e-6)


# Fixed when a collection is created; ef_search can be changed later.
BUILD_SETTINGS = ("space", "ef_construction", "max_neighbors")


def matching_collection(client, full, name: str, embedding_function):
    """The public collection, with the full collection's HNSW settings so searches behave the same.

    The full collection searches with a much larger ef_search than Chroma's default, which matters for searches
    restricted to a publisher's or month's passages.
    """
    hnsw = full.configuration["hnsw"]
    settings = {key: hnsw[key] for key in (*BUILD_SETTINGS, "ef_search")}
    public = client.get_or_create_collection(name, embedding_function=embedding_function,
                                             configuration={"hnsw": settings})
    current = public.configuration["hnsw"]
    if any(current[key] != hnsw[key] for key in BUILD_SETTINGS):
        raise ValueError(f"Collection {name} was built with other HNSW settings; delete it and build again.")
    if current["ef_search"] != hnsw["ef_search"]:
        public.modify(configuration={"hnsw": {"ef_search": hnsw["ef_search"]}})
    return public


def remove_excluded(public, allowed: set[str]):
    """Delete the vectors of every publisher not allowed, before anything else can fail, so a publisher just
    switched off stops being searchable even if the rest of the build fails."""
    public.delete(where={"source_id": {"$nin": sorted(allowed)}})


def build_public_index(full_corpus: Path, full_collection, corpus: Path, keywords: Path, collection,
                       allowed: set[str]) -> dict:
    """Write the public corpus, its keyword index generation and its collection, beside the full index."""
    remove_excluded(collection, allowed)
    counts = public_corpus(full_corpus, corpus, allowed)
    build_keyword_index(keywords, corpus)
    with closing(open_corpus(corpus)) as db:
        ids = [row[0] for row in db.execute("SELECT id FROM passages ORDER BY position")]
    counts["vectors_written"] = copy_vectors(full_collection, collection, ids)
    return counts
