"""Build the public index: the full index without the publishers whose text may not go on a public site.

Which publishers are allowed is read from the source registry (`scripts.sources.registry.public_publishers`), as
the AWS index bundle also reads it: a publisher without a licence, a credit line and `"public_index": true` is left
out. Nothing is re-exported or re-embedded: the public corpus is the full corpus minus those passages (same IDs,
same bytes), and the public collection's vectors are copied from the full collection by passage ID.

Where the store's directory is given, the two collections are compared by reading Chroma's files (`chroma_store`)
rather than through Chroma, which would load both vector indexes into memory; a night with nothing new then writes
nothing and loads neither. If those files are not laid out as tested, the comparison runs through Chroma as before,
and the counts carry a notice saying so.
"""

from contextlib import closing
from itertools import batched
from pathlib import Path
import shutil
import sqlite3
from tempfile import TemporaryDirectory
from uuid import UUID

import chromadb
from filelock import FileLock
import numpy as np

from scripts.retrieval.corpus import open_corpus
from scripts.retrieval.keyword import build_keyword_index_apart

from . import chroma_store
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

    Only passages that are new or changed are written. Rewriting a vector that has not changed is slow, and with more
    than one worker it can leave another passage that search never finds (scripts/__init__.py). A passage left over from an earlier build that is no longer wanted is removed.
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


def copy_vectors_from_files(directory, full, public, ids: list[str], batch_size=1000) -> dict:
    """copy_vectors, comparing the two collections from the store's files: the same writes, without loading either
    vector index to compare. Only the public collection is opened through Chroma, and only when it must change.
    Raises chroma_store.LayoutChanged, before writing anything, if the files cannot be read as tested."""
    with chroma_store.Store(directory) as store:
        source, target = store.collection(full.name), store.collection(public.name)
        held, wanted = target.passages(), set(ids)
        stale = [key for key in held if key not in wanted]
        offered = source.passages()
        if missing := sorted(set(ids) - set(offered)):
            raise ValueError(f"{len(missing)} passages have no vector in the full collection, such as {missing[0]}.")
        source_vectors, target_vectors = source.vectors(), target.vectors()
        write, relabel = set(), set()
        same_text = []
        for key in ids:
            if key not in held or held[key].text_sha256 != offered[key].text_sha256:
                write.add(key)
            else:
                same_text.append(key)
        for batch in batched(target_vectors.order(same_text), batch_size):
            batch = list(batch)
            differs = np.any(np.abs(source_vectors.get(batch) - target_vectors.get(batch)) > VECTOR_TOLERANCE, axis=1)
            for key, changed in zip(batch, differs.tolist(), strict=True):
                if changed:
                    write.add(key)
                elif held[key].metadata_sha256 != offered[key].metadata_sha256:
                    relabel.add(key)
        # Writing changes the public collection's files, so its vectors were compared above; what each batch
        # writes is read just before it, from rows the earlier batches did not touch, so memory stays one batch.
        for batch in batched(stale, batch_size):
            public.delete(ids=list(batch))
        written = updated = 0
        for batch in batched([key for key in ids if key in write or key in relabel], batch_size):
            batch = list(batch)
            offered_records, held_records = source.records(batch), target.records([k for k in batch if k in held])
            metadata = {key: replacing(held_records[key][1] if key in held_records else None, offered_records[key][1])
                        for key in batch}
            if rewrite := [key for key in batch if key in write]:
                public.upsert(ids=rewrite, embeddings=source_vectors.get(rewrite),
                              documents=[offered_records[key][0] for key in rewrite],
                              metadatas=[metadata[key] for key in rewrite])
            if relabelled := [key for key in batch if key not in write]:
                public.update(ids=relabelled, metadatas=[metadata[key] for key in relabelled])
            written += len(rewrite)
            updated += len(relabelled)
    return {"vectors_written": written, "metadata_updated": updated}


def synchronise(full, public, ids, directory=None) -> dict:
    """Bring the public collection in line with the full one, from the store's files where they can be read.
    Damaged files (chroma_store.Damaged) stop the build, with nothing written: Chroma would read the same files."""
    if directory is not None:
        try:
            return copy_vectors_from_files(directory, full, public, ids)
        except chroma_store.LayoutChanged as error:
            notice = (f"The collections were compared through Chroma, which loads both vector indexes, because "
                      f"its files could not be read directly: {error}")
            return copy_vectors(full, public, ids) | {"notice": notice}
    return copy_vectors(full, public, ids)


# Fixed when a collection is created; ef_search can be changed later.
BUILD_SETTINGS = ("space", "ef_construction", "max_neighbors")


def drop_collection(directory: Path, name: str):
    """Delete a collection, if it is there, and its vector folder, which Chroma leaves behind (1.4 GB for the public one).

    Only the folders this collection's own segments had are removed, and only once the store's database no longer names
    them, so no folder that any collection uses is touched. No client may have the store open."""
    def segments(where="", values=()):
        with closing(sqlite3.connect((directory / chroma_store.DATABASE).resolve().as_uri() + "?mode=ro", uri=True)) as db:
            return {row[0] for row in db.execute("SELECT s.id FROM segments s LEFT JOIN collections c "
                                                 f"ON c.id = s.collection {where}", values)}

    with closing(chromadb.PersistentClient(path=str(directory))) as client:
        if name not in {collection.name for collection in client.list_collections()}:
            return
        own = segments("WHERE c.name = ?", (name,))
        client.delete_collection(name)
    for segment in own - segments():
        folder = directory / str(UUID(segment))  # a folder's name, never a path
        if folder.is_dir() and not folder.is_symlink():
            shutil.rmtree(folder, ignore_errors=True)  # what cannot be removed only takes space


def matching_collection(client, full, name: str, embedding_function):
    """The public collection, with the full collection's HNSW settings so searches behave the same.

    The full collection searches with a much larger ef_search than Chroma's default, which matters for searches
    restricted to a publisher's or month's passages.
    """
    hnsw = full.configuration["hnsw"]
    settings = {key: hnsw[key] for key in (*BUILD_SETTINGS, "ef_search")}
    # Not get_or_create_collection: for a collection that exists, Chroma 1.5.9 undoes its unfinished write only after the
    # call returns, and a change of the settings right behind it can then find the database locked.
    try:
        public = client.get_collection(name, embedding_function=embedding_function)
    except chromadb.errors.NotFoundError:
        public = client.create_collection(name, embedding_function=embedding_function, configuration={"hnsw": settings})
    current = public.configuration["hnsw"]
    if any(current[key] != hnsw[key] for key in BUILD_SETTINGS):
        raise ValueError(f"Collection {name} was built with other HNSW settings; delete it and build again.")
    if current["ef_search"] != hnsw["ef_search"]:
        public.modify(configuration={"hnsw": {"ef_search": hnsw["ef_search"]}})
    return public


def remove_excluded(public, allowed: set[str], directory=None):
    """Delete the vectors of every publisher not allowed, before anything else can fail, so a publisher just
    switched off stops being searchable even if the rest of the build fails. Where the store's files show no passage
    outside the allowed publishers (a passage without one counts as outside), Chroma's scan of every passage is
    skipped, since it would delete nothing."""
    if directory is not None:
        try:
            with chroma_store.Store(directory) as store:
                if store.collection(public.name).where_not("source_id", allowed) == 0:
                    return
        except (chroma_store.LayoutChanged, chroma_store.Damaged):
            pass  # Chroma's own scan decides, and the comparison that follows stops on damaged files
    public.delete(where={"source_id": {"$nin": sorted(allowed)}})


def build_public_index(full_corpus: Path, full_collection, corpus: Path, keywords: Path, collection,
                       allowed: set[str], store: Path | None = None) -> dict:
    """Write the public corpus, its keyword index generation and its collection, beside the full index.

    store is the Chroma store's directory, where both collections are kept; given, they are compared from its files.
    The keyword index is built again only if the public corpus changed."""
    remove_excluded(collection, allowed, store)
    counts = public_corpus(full_corpus, corpus, allowed)
    build_keyword_index_apart(keywords, corpus, unless_unchanged=True)
    with closing(open_corpus(corpus)) as db:
        ids = [row[0] for row in db.execute("SELECT id FROM passages ORDER BY position")]
    return counts | synchronise(full_collection, collection, ids, store)
