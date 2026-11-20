"""Build and search a local BM25S index over the project's passage corpus."""

import argparse
from contextlib import closing, contextmanager
from dataclasses import dataclass
from functools import lru_cache
import json
from pathlib import Path
import shutil
import sqlite3
from tempfile import TemporaryDirectory
from uuid import uuid4

import bm25s
from filelock import FileLock
import numpy as np

from scripts.passage_corpus import Passage, corpus_path, open_corpus


ARCHIVE = Path(__file__).resolve().parents[1] / "data/eia.sqlite3"


# The corpus and each question share these rules. Keep one-character numbers and series codes.
TOKEN_OPTIONS = {"stopwords": "en", "token_pattern": r"(?u)\b\w+\b", "show_progress": False}


def keyword_index_path(archive: Path) -> Path:
    return archive.with_suffix(".bm25s") / "CURRENT"


@lru_cache(maxsize=1)
def _load_model(directory):
    return bm25s.BM25.load(directory, mmap=True, load_corpus=False)


@contextmanager
def open_keyword_index(path):
    """Open one matching generation of sparse scores and passage metadata."""
    with FileLock(str(path) + ".lock"):
        directory = path.parent / path.read_text().strip()
        uri = (directory / "passages.sqlite3").resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as db:
            model = _load_model(directory) if (directory / "params.index.json").is_file() else None
            yield model, db


@contextmanager
def keyword_index_destination(path, corpus):
    """Save the exact ordered IDs, text and citations alongside the native BM25 files."""
    root = path.parent
    root.mkdir(parents=True, exist_ok=True)
    with FileLock(str(path) + ".build.lock"), TemporaryDirectory(dir=root) as tmp:
        staging = Path(tmp) / "index"
        staging.mkdir()
        with closing(sqlite3.connect(staging / "passages.sqlite3")) as catalog:
            corpus.backup(catalog)
        yield staging

        # Publish the model and citation mapping together; a failed build leaves CURRENT usable.
        generation = uuid4().hex
        pointer = Path(tmp) / "CURRENT"
        pointer.write_text(generation)
        with FileLock(str(path) + ".lock"):
            previous = path.read_text().strip() if path.exists() else None
            staging.replace(root / generation)
            pointer.replace(path)
            if previous and len(previous) == 32 and all(c in "0123456789abcdef" for c in previous):
                _load_model.cache_clear()
                shutil.rmtree(root / previous, ignore_errors=True)


def build_keyword_index(path, corpus_file):
    with closing(open_corpus(corpus_file)) as corpus:
        corpus.execute("BEGIN")
        count = corpus.execute("SELECT COUNT(*) FROM passages").fetchone()[0]
        texts = (row[0] for row in corpus.execute("SELECT text FROM passages ORDER BY position"))
        tokens = bm25s.tokenize(texts, return_ids=True, **TOKEN_OPTIONS)
        with keyword_index_destination(path, corpus) as directory:
            if tokens.vocab:
                retriever = bm25s.BM25(method="lucene", csc_backend="auto")
                retriever.index(tokens, show_progress=False)
                retriever.save(directory, show_progress=False)
    return count


@dataclass
class KeywordHit(Passage):
    keyword_rank: int
    bm25: float


def keyword_hits(model, db, tokens, limit, snapshots=None):
    """BM25S returns corpus positions. Map them back to the original citable passage IDs."""
    if limit < 1:
        raise ValueError("Choose a positive number of results.")
    if model is None or snapshots == [] or not any(t in model.vocab_dict for t in tokens):
        return []
    count = model.scores["num_docs"]
    mask = None
    if snapshots is not None:
        positions = db.execute("SELECT position FROM passages WHERE snapshot_id IN (SELECT value FROM json_each(?))",
                               (json.dumps(snapshots),))
        eligible = np.fromiter((row[0] for row in positions), dtype=np.intp)
        if not len(eligible):
            return []
        mask = np.zeros(count, dtype=np.float32)
        mask[eligible] = 1.0
        count = len(eligible)
    positions, scores = model.retrieve([tokens], k=min(limit, count), weight_mask=mask, show_progress=False)
    hits = []
    for pos, score in zip(positions[0], scores[0], strict=True):
        if score <= 0:
            continue
        key, text, meta = db.execute("SELECT id, text, metadata FROM passages WHERE position=?", (int(pos),)).fetchone()
        hits.append(KeywordHit(key, text, json.loads(meta), keyword_rank=len(hits) + 1, bm25=float(score)))
    return hits


def search_bm25(query, k=10, *, index_path=None):
    path = index_path if index_path is not None else keyword_index_path(ARCHIVE)
    tokens = bm25s.tokenize([query], return_ids=False, **TOKEN_OPTIONS)[0]
    with open_keyword_index(path) as (model, db):
        return keyword_hits(model, db, tokens, k)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=ARCHIVE, help="Use the passage corpus and index beside this archive")
    actions = parser.add_mutually_exclusive_group(required=True)
    actions.add_argument("--build", action="store_true", help="Build from the local passage corpus")
    actions.add_argument("--query", help="Search the saved BM25 index")
    parser.add_argument("-k", type=int, default=10, help="Maximum number of keyword results")
    args = parser.parse_args()
    index = keyword_index_path(args.archive)
    if args.build:
        source = corpus_path(args.archive)
        if not source.is_file():
            parser.error(f"Missing passage corpus {source}. Export it with python -m scripts.index_articles --export-passages --db {args.archive}")
        count = build_keyword_index(index, source)
        print(f"Indexed {count:,} passages in {index.parent}.")
        return
    if not index.is_file():
        parser.error("Build the keyword index first with --build.")
    if args.k < 1:
        parser.error("Choose a positive result count.")
    hits = search_bm25(args.query, args.k, index_path=index)
    for hit in hits:
        print(f"{hit.keyword_rank}. [{hit.bm25:.2f}] {hit.id}  {hit.text[:160]}")
    if not hits:
        print("No passages matched the query terms.")


if __name__ == "__main__":
    main()
