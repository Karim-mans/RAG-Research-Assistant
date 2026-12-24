"""Build and search a local BM25S index over the project's passage corpus."""

from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from contextlib import closing, contextmanager, nullcontext
from dataclasses import dataclass
from functools import lru_cache
import hashlib
import json
import multiprocessing
import os
from pathlib import Path
import shutil
import sqlite3
from tempfile import TemporaryDirectory
from uuid import uuid4

import bm25s
from filelock import FileLock
import numpy as np

from .corpus import Passage, open_corpus


ARCHIVE = Path(__file__).resolve().parents[2] / "data/eia.sqlite3"


# The corpus and each question share these rules. Keep one-character numbers and series codes.
TOKEN_OPTIONS = {"stopwords": "en", "token_pattern": r"(?u)\b\w+\b", "show_progress": False}


def keyword_index_path(archive: Path) -> Path:
    return archive.with_suffix(".bm25s") / "CURRENT"


@lru_cache(maxsize=1)
def _load_model(directory):
    return bm25s.BM25.load(directory, mmap=True, load_corpus=False)


@contextmanager
def open_catalog(path):
    """Open the current generation's passage catalog (a copy of the corpus it was built from) and its folder.

    The lock keeps a rebuild from deleting the generation being read. An index whose folder is not writable (the
    server mounts the served index read-only) has no rebuild to wait for, and the lock file could not be created.
    """
    with FileLock(str(path) + ".lock") if os.access(path.parent, os.W_OK) else nullcontext():
        directory = path.parent / path.read_text().strip()
        uri = (directory / "passages.sqlite3").resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as db:
            yield directory, db


class Damaged(RuntimeError):
    """A keyword index generation whose model files cannot be read (missing, empty or cut short). A RuntimeError, as
    the read errors it replaces were caught: a search failing on it after the research agent saved a draft keeps
    that draft, marked cut short, as any failed search does."""


@contextmanager
def open_keyword_index(path):
    """Open one matching generation of sparse scores and passage metadata."""
    with open_catalog(path) as (directory, db):
        try:
            model = _load_model(directory) if (directory / "params.index.json").is_file() else None
        except (OSError, EOFError, ValueError, KeyError, TypeError, AttributeError) as error:
            raise Damaged(f"The keyword index in {directory} cannot be read: {type(error).__name__}: {error}. "
                          "Build it again.") from error
        yield model, db


BUILDING = ".building-"  # a build's working folder, beside the generations


def _is_generation(name):
    return len(name) == 32 and all(c in "0123456789abcdef" for c in name)


def _clear_leftovers(path):
    """Remove what a build that was killed left beside the generations: its working folder (named BUILDING..., or
    tmp... by builds before that name), and a generation it moved into place but never made current, while the pointer
    names a generation that exists (if it does not, every generation is kept for a person to choose from). Called under
    the build lock, so no other build is running; generations are removed under the readers' lock, and never the
    current one. A process that still has a removed generation's model mapped keeps reading it: the files leave the
    folder, not the process."""
    root = path.parent
    for folder in root.iterdir():
        if folder.is_dir() and folder.name.startswith((BUILDING, "tmp")):
            shutil.rmtree(folder, ignore_errors=True)
    with FileLock(str(path) + ".lock"):
        current = path.read_text().strip() if path.exists() else None
        if not current or not (root / current).is_dir():
            return  # with no generation named, one of them may be the one to point at again by hand: keep them all
        for folder in root.iterdir():
            if folder.is_dir() and _is_generation(folder.name) and folder.name != current:
                shutil.rmtree(folder, ignore_errors=True)


@contextmanager
def keyword_index_destination(path, corpus):
    """Save the exact ordered IDs, text and citations alongside the native BM25 files."""
    root = path.parent
    root.mkdir(parents=True, exist_ok=True)
    with FileLock(str(path) + ".build.lock"):
        _clear_leftovers(path)  # a killed build's folders would otherwise stay, up to a whole index each
        with TemporaryDirectory(dir=root, prefix=BUILDING) as tmp:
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
                if previous and _is_generation(previous):
                    _load_model.cache_clear()
                    shutil.rmtree(root / previous, ignore_errors=True)


# How a generation is built. Saved in it, so an unchanged corpus is rebuilt anyway after this changes.
RECIPE = "recipe.json"


def _recipe():
    return json.dumps({"bm25s": bm25s.__version__, "method": "lucene", "tokens": TOKEN_OPTIONS}, sort_keys=True)


def _corpus_digest(db):
    """A digest of everything a generation's catalog copies from the corpus: its tables' definitions and rows."""
    digest = hashlib.sha256()
    for (sql,) in db.execute("SELECT sql FROM sqlite_master WHERE sql IS NOT NULL ORDER BY type, name"):
        digest.update(sql.encode() + b"\0")
    for table, order in (("passages", "position"), ("releases", "snapshot_id")):
        for row in db.execute(f"SELECT * FROM {table} ORDER BY {order}"):
            digest.update(json.dumps(row, ensure_ascii=False).encode() + b"\n")
    return digest.hexdigest()


# The files BM25S saves for a model (a corpus with no words has none).
MODEL_FILES = ("params.index.json", "vocab.index.json", "data.csc.index.npy", "indices.csc.index.npy",
               "indptr.csc.index.npy")


def _model_intact(directory, count):
    """Whether a generation's model is whole and scores `count` passages: every file present and readable, the
    passage count it records, and score arrays of the lengths their index says. Arrays are mapped, not read: a file
    cut short fails to map."""
    if not (directory / MODEL_FILES[0]).is_file():
        return count == 0
    if not all((directory / name).is_file() for name in MODEL_FILES):
        return False
    params = json.loads((directory / "params.index.json").read_text())
    vocab = json.loads((directory / "vocab.index.json").read_text())
    data, indices, indptr = (np.load(directory / name, mmap_mode="r", allow_pickle=False)
                             for name in ("data.csc.index.npy", "indices.csc.index.npy", "indptr.csc.index.npy"))
    return (params.get("num_docs") == count and isinstance(vocab, dict)
            and data.ndim == indices.ndim == indptr.ndim == 1 and len(indptr) in (len(vocab), len(vocab) + 1)
            and int(indptr[0]) == 0 and int(indptr[-1]) == len(data) == len(indices))


def is_current(path, corpus):
    """Whether the current generation was built, by this recipe, from exactly this corpus (an open connection), and
    its model is whole. A damaged one is not current, so it is built again."""
    if not path.exists():
        return False
    try:
        with open_catalog(path) as (directory, catalog):
            recipe = directory / RECIPE
            count = corpus.execute("SELECT COUNT(*) FROM passages").fetchone()[0]
            return (recipe.is_file() and recipe.read_text() == _recipe()
                    and _corpus_digest(catalog) == _corpus_digest(corpus) and _model_intact(directory, count))
    except (OSError, EOFError, sqlite3.Error, ValueError, TypeError, KeyError, IndexError, AttributeError):
        return False  # a file missing, empty or cut short (np.load raises EOFError on an empty array file)


def build_keyword_index(path, corpus_file, unless_unchanged=False):
    """Build a new generation from the corpus; with unless_unchanged, keep the current one if it was built from the
    same corpus by the same recipe. Returns the number of passages."""
    with closing(open_corpus(corpus_file)) as corpus:
        corpus.execute("BEGIN")
        count = corpus.execute("SELECT COUNT(*) FROM passages").fetchone()[0]
        if unless_unchanged and is_current(path, corpus):
            return count
        texts = (row[0] for row in corpus.execute("SELECT text FROM passages ORDER BY position"))
        tokens = bm25s.tokenize(texts, return_ids=True, **TOKEN_OPTIONS)
        with keyword_index_destination(path, corpus) as directory:
            if tokens.vocab:
                retriever = bm25s.BM25(method="lucene", csc_backend="auto")
                retriever.index(tokens, show_progress=False)
                retriever.save(directory, show_progress=False)
            (directory / RECIPE).write_text(_recipe())
    return count


def build_keyword_index_apart(path, corpus_file, unless_unchanged=False, build=None):
    """build_keyword_index in a child process of its own, which returns the build's memory to the system when it exits.

    A process that builds it in place keeps part of the build's memory afterwards (about 250 MB measured on the
    Mac's public index; more on a synthetic corpus of longer passages), which the nightly run would carry into
    loading a vector index on the 2 GB server. The child costs about 75 MB more at its peak than building in place.
    The child is started afresh (spawn), not forked from a process holding Chroma's threads. Whatever stops it, an
    error or the system killing it for memory, raises here, so the step fails rather than passing. build stands in for
    build_keyword_index in tests (a module-level function, so the child can import it)."""
    context = multiprocessing.get_context("spawn")
    with ProcessPoolExecutor(max_workers=1, mp_context=context) as pool:
        try:
            return pool.submit(build or build_keyword_index, Path(path), Path(corpus_file), unless_unchanged).result()
        except BrokenProcessPool as error:
            raise RuntimeError(f"The keyword index build for {path} stopped without finishing (its process ended, "
                               "perhaps killed for memory); the current generation is kept.") from error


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
