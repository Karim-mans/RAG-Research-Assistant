"""Move the public collection into its own Chroma store, or go back to keeping it in the full collection's store.

The nightly switch stages the public collection into a bundle. While the public collection shares a store with the
full one (every passage, Bank of England included), staging copies that whole database, deletes the full collection
from the copy and compacts what is left: most of the switch step. Kept in its own store (`chroma-public`, beside
`chroma`), the public collection is compacted straight into the bundle, and the full index never enters the store
that bundles are made from.

    uv run python -m scripts.deploy.public_store --move     # once, supervised, with no nightly run going
    uv run python -m scripts.deploy.public_store --undo     # rollback: back to the public collection in `chroma`

--move makes the new store the way staging makes a bundle's (scripts.deploy.bundle._copy_store: the other
collections deleted from a copy, the database compacted, no deleted passages or their logged text, nothing past the
vectors), merges the full-text index the deletion left marked, checks that it holds the same passages, text, metadata and vectors as the collection it came from, and only
then renames it into place. It holds the archive's writer lock throughout, so no nightly run or Mac check-out writes
meanwhile, and refuses while the archive is checked out. The public collection in `chroma` is left as it was, so
--undo (or a release from before this change, which knows nothing of `chroma-public`) serves from it again; the next
nightly run brings it up to date, writing only what changed. Removing it from `chroma` is a later, separate step.
"""

import argparse
from contextlib import closing
from itertools import batched
import os
from pathlib import Path
import shutil
import sqlite3

import numpy as np

from scripts.daily.checkout import archive_lock, current_checkout, describe, stamp
from scripts.ingestion.storage import ROOT
from scripts.indexing import chroma_store
from scripts.indexing.embeddings import COLLECTION
from scripts.retrieval.index import separate_public_store

from . import bundle

PUBLIC_COLLECTION = f"{COLLECTION}-public"
BATCH = 1000


class MoveError(Exception):
    """The public collection was not moved, or not moved back. Nothing in use was changed."""


def move(chroma: Path, archive: Path, collection: str = PUBLIC_COLLECTION) -> dict:
    """Make the public collection's own store from the one it shares with the full collection, and put it in place."""
    chroma = Path(chroma)
    target = separate_public_store(chroma)
    if target.exists():
        raise MoveError(f"{target} already exists: the public collection has its own store.")
    with archive_lock(archive):
        if held := current_checkout(archive):
            raise MoveError(f"The archive is {describe(held)}; move the public collection once it is checked in.")
        staging = chroma.parent / f".{target.name}.moving-{stamp()}"
        try:
            bundle._copy_store(chroma, collection, staging)
            compact_search_text(staging)
            counts = same_collection(chroma, staging, collection)
            os.rename(staging, target)  # all at once: the nightly run finds the new store whole or not at all
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise
    return counts | {"store": str(target)}


def compact_search_text(store: Path):
    """Merge Chroma's full-text index into one segment and compact the database. Deleting the full collection from
    the copy leaves a deletion marker in that index for each of its passages (about 3 of the 5 GB on the full-size
    stand-in); merging drops them, leaving the same index. Done on the new store before it is checked and used."""
    database = Path(store) / chroma_store.DATABASE
    compacted = database.with_name(database.name + ".compact")
    with closing(sqlite3.connect(database)) as db:
        with db:
            db.execute("INSERT INTO embedding_fulltext_search(embedding_fulltext_search) VALUES('optimize')")
        db.execute("VACUUM INTO ?", (str(compacted),))  # beside it, not in the system's temporary folder
    os.replace(compacted, database)


def undo(chroma: Path, archive: Path) -> Path:
    """Stop using the public collection's own store: rename it aside (kept, not deleted), so the public collection in
    the full one's store is used again."""
    chroma = Path(chroma)
    target = separate_public_store(chroma)
    if not target.exists():
        raise MoveError(f"{target} does not exist: the public collection is already kept in {chroma}.")
    with archive_lock(archive):
        retired = chroma.parent / f".{target.name}.retired-{stamp()}"
        os.rename(target, retired)
    return retired


def same_collection(source: Path, copy: Path, collection: str) -> dict:
    """Check that the copy holds this collection alone, with the same passages, text, metadata and vectors (to the
    bit) as the source's; raise MoveError otherwise."""
    with closing(sqlite3.connect((Path(copy) / chroma_store.DATABASE).as_uri() + "?mode=ro", uri=True)) as db:
        names = sorted(row[0] for row in db.execute("SELECT name FROM collections"))
    if names != [collection]:
        raise MoveError(f"The new store holds {names}, not {collection} alone.")
    try:
        with chroma_store.Store(source) as old_store, chroma_store.Store(copy) as new_store:
            old, new = old_store.collection(collection), new_store.collection(collection)
            passages = old.passages()
            if new.passages() != passages:
                raise MoveError("The new store's passages, text or metadata differ from the collection's.")
            old_vectors, new_vectors = old.vectors(), new.vectors()
            for batch in batched(old_vectors.order(list(passages)), BATCH):
                if not np.array_equal(old_vectors.get(list(batch)), new_vectors.get(list(batch))):
                    raise MoveError("The new store's vectors differ from the collection's.")
    except chroma_store.LayoutChanged as error:
        raise MoveError(f"The stores could not be compared from their files, so nothing was moved: {error}") from error
    return {"passages": len(passages)}


def main():
    parser = argparse.ArgumentParser(prog="uv run python -m scripts.deploy.public_store", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--db", type=Path, default=ROOT / "data/eia.sqlite3", help="The archive (its writer lock).")
    parser.add_argument("--chroma-dir", type=Path, default=ROOT / "data/chroma")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--move", action="store_true", help="Give the public collection its own store.")
    action.add_argument("--undo", action="store_true", help="Go back to the public collection in --chroma-dir.")
    args = parser.parse_args()
    try:
        if args.move:
            counts = move(args.chroma_dir, args.db)
            print(f"Moved {counts['passages']:,} public passages into {counts['store']}. The copy in "
                  f"{args.chroma_dir} is left as it was, for --undo.")
        else:
            retired = undo(args.chroma_dir, args.db)
            print(f"The public collection is kept in {args.chroma_dir} again; its own store was renamed to {retired}.")
    except MoveError as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
