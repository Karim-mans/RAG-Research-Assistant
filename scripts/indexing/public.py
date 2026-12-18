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

from .embeddings import replacing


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


# Chroma's cosine store rescales a vector on insert, so a copy can differ from its original in the last float32 digit
# (at most 1.5e-8 per number over the 217,504 public passages on 2026-12-18).
VECTOR_TOLERANCE = 1e-6


def passages_held(collection, ids):
    """What a collection holds for these passages: {passage ID: (vector, text, metadata)}."""
    rows = collection.get(ids=ids, include=["embeddings", "documents", "metadatas"])
    return dict(zip(rows["ids"], zip(rows["embeddings"], rows["documents"], rows["metadatas"], strict=True), strict=True))


def changed_passages(source, held):
    """The passage IDs to write whole (new, or another text or vector), and those where only the metadata differs."""
    write, relabel = [], []
    for key, (vector, text, metadata) in source.items():
        if key not in held:
            write.append(key)
            continue
        old_vector, old_text, old_metadata = held[key]
        if old_text != text or not np.allclose(old_vector, vector, rtol=0, atol=VECTOR_TOLERANCE):
            write.append(key)
        elif old_metadata != metadata:
            relabel.append(key)
    return write, relabel


def copy_vectors(full, public, ids: list[str], batch_size=1000) -> dict:
    """Bring the public collection in line with the full one: nothing is embedded again.

    Only passages that are new or changed are written. Rewriting a vector that has not changed is not harmless: Chroma
    applies writes in parallel, and hnswlib's rewrite of an old vector can drop the link to one added at the same
    moment, which search then never finds. A passage left over from an earlier build that is no longer wanted is removed.
    """
    wanted = set(ids)
    stale = [key for key in public.get(include=[])["ids"] if key not in wanted]
    for batch in batched(stale, batch_size):
        public.delete(ids=list(batch))
    written = updated = 0
    for batch in batched(ids, batch_size):
        source, held = passages_held(full, list(batch)), passages_held(public, list(batch))
        if missing := sorted(set(batch) - set(source)):
            raise ValueError(f"{len(missing)} passages have no vector in the full collection, such as {missing[0]}.")
        write, relabel = changed_passages(source, held)
        metadata = {key: replacing(held[key][2] if key in held else None, source[key][2]) for key in (*write, *relabel)}
        if write:
            public.upsert(ids=write, embeddings=[source[key][0] for key in write],
                          documents=[source[key][1] for key in write], metadatas=[metadata[key] for key in write])
        if relabel:
            public.update(ids=relabel, metadatas=[metadata[key] for key in relabel])
        written += len(write)
        updated += len(relabel)
    return {"vectors_written": written, "metadata_updated": updated}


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
    return counts | copy_vectors(full_collection, collection, ids)
