"""Read a Chroma store's passages straight from its files, read-only, without loading a vector index.

Opening a collection through Chroma, even to read only its text, loads its whole vector index into memory (about
1.4 GB for the public collection). The nightly run compares two collections and checks a bundle against its manifest;
done through Chroma, those steps held both vector indexes at once and swapped for most of their time on the 2 GB server.
This module reads the same answers from the store's own database and vector files instead:

- IDs, text and metadata from the metadata segment's tables in chroma.sqlite3, which Chroma writes as each call
  returns (its max_seq_id must have reached the newest log entry, or the store is refused);
- vectors from the vector segment's hnswlib files (data_level0.bin, length.bin and index_metadata.pickle), mapped
  into memory page by page, plus the writes still waiting in Chroma's log (embeddings_queue) that it has not yet
  flushed to those files. A flushed vector is exactly what Chroma's own `get` returns: the stored unit vector times its
  length. One still in the log is read as it was written; Chroma may return it rescaled, which differs in the last
  float32 digit (well within public.VECTOR_TOLERANCE, the difference a comparison ignores).

The layout is Chroma's internal one, so it is read only for the version it was tested with (TESTED_CHROMA, pinned
in pyproject.toml) and only after checking the tables, columns, segment types and file headers it relies on. Anything
else raises LayoutChanged, and callers then do what they did before, through Chroma, and say so in the run's record.
Files that are laid out as tested but missing, cut short or inconsistent with each other raise Damaged instead: Chroma
would read the same damaged files, so callers stop rather than fall back.
Nothing here writes to the store. Nothing may write to it meanwhile; the daily run holds the archive's writer lock.
"""

from contextlib import closing
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import pickle
import shutil
import sqlite3
import struct
from tempfile import TemporaryDirectory

import chromadb
import numpy as np

TESTED_CHROMA = "1.5.9"
DATABASE = "chroma.sqlite3"
DOCUMENT_KEY = "chroma:document"
VECTOR_SEGMENT = "urn:chroma:segment/vector/hnsw-local-persisted"
METADATA_SEGMENT = "urn:chroma:segment/metadata/sqlite"
# The log's operation codes (chromadb/db/mixins/embeddings_queue.py).
ADD, UPDATE, UPSERT, DELETE = 0, 1, 2, 3
# The columns this module reads, by table; any missing one means another layout.
COLUMNS = {
    "collections": {"id", "name", "dimension", "config_json_str", "schema_str"},
    "segments": {"id", "type", "scope", "collection"},
    "embeddings": {"id", "segment_id", "embedding_id", "seq_id"},
    "embedding_metadata": {"id", "key", "string_value", "int_value", "float_value", "bool_value"},
    "embedding_metadata_array": {"id", "key"},
    "embeddings_queue": {"seq_id", "operation", "topic", "id", "vector", "encoding"},
    "max_seq_id": {"segment_id", "seq_id"},
}
# hnswlib's saved header as Chroma writes it: format version, then hnswlib's own fields.
HEADER = struct.Struct("<IQQQQQQiIQQQdQ")
HEADER_VERSION = 1
DELETED_MARK = 1  # in the third byte of an element's level-0 link list header


class LayoutChanged(Exception):
    """The store is not laid out as this module expects, or not in a state it can read. Read it through Chroma."""


class Damaged(Exception):
    """The store is laid out as expected, but its files are missing, cut short or contradict each other. Reading it
    through Chroma would read the same files, so the caller stops: the collection needs rebuilding or restoring."""


@dataclass(frozen=True)
class Passage:
    """One passage as a collection holds it: digests of its text and metadata, which is all a comparison needs."""

    text_sha256: str | None  # of the text's UTF-8 bytes, as bundle.py digests text; None if it has no text
    metadata_sha256: str


def _space(config, schema):
    """The distance a collection was created with, as Chroma records it; None if it cannot be found."""
    try:
        space = json.loads(schema or "{}")["keys"]["#embedding"]["float_list"]["vector_index"]["config"]["space"]
    except (ValueError, KeyError, TypeError):
        try:
            space = json.loads(config or "{}")["hnsw"]["space"]
        except (ValueError, KeyError, TypeError):
            return None
    return space


def check_version():
    if chromadb.__version__ != TESTED_CHROMA:
        raise LayoutChanged(f"Chroma is {chromadb.__version__}; its files are read directly only for "
                            f"{TESTED_CHROMA}, the version this was tested with.")


def metadata_digest(metadata):
    """A digest that is equal exactly when two metadata dictionaries, as Chroma's `get` returns them, are equal."""
    return hashlib.sha256(json.dumps(metadata or {}, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class Store:
    """A Chroma store opened read-only. Use as a context manager, or close() it."""

    def __init__(self, directory):
        check_version()
        self.directory = Path(directory)
        path = self.directory / DATABASE
        if not path.is_file():
            raise LayoutChanged(f"No {DATABASE} in {self.directory}.")
        self.db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            self._check_tables()
        except BaseException:
            self.db.close()
            raise

    def close(self):
        self.db.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def _check_tables(self):
        for table, wanted in COLUMNS.items():
            found = {row[1] for row in self.db.execute(f"PRAGMA table_info({table})")}
            if missing := wanted - found:
                raise LayoutChanged(f"Chroma's table {table} has no column {', '.join(sorted(missing))}.")

    def collection(self, name):
        return Collection(self, name)


class Collection:
    """One collection of a Store: its passages from the metadata segment, its vectors from the vector segment."""

    def __init__(self, store, name):
        self.store, self.name = store, name
        db = store.db
        row = db.execute("SELECT id, dimension, config_json_str, schema_str FROM collections WHERE name = ?",
                         (name,)).fetchone()
        if row is None:
            raise LayoutChanged(f"The Chroma store at {store.directory} has no collection {name}.")
        self.id, self.dimension, config, schema = row
        self.space = _space(config, schema)  # None in a record without it: the vector files then show it
        if self.space not in ("cosine", None):
            raise LayoutChanged(f"Collection {name} is a {self.space} index, not a cosine one.")
        segments = dict(db.execute("SELECT type, id FROM segments WHERE collection = ?", (self.id,)).fetchall())
        if set(segments) != {VECTOR_SEGMENT, METADATA_SEGMENT}:
            raise LayoutChanged(f"Collection {name} has segments {sorted(segments)}, not one local vector and one "
                                "metadata segment.")
        self.metadata_segment, self.vector_segment = segments[METADATA_SEGMENT], segments[VECTOR_SEGMENT]
        applied = dict(db.execute("SELECT segment_id, seq_id FROM max_seq_id WHERE segment_id IN (?, ?)",
                                  (self.metadata_segment, self.vector_segment)).fetchall())
        # The log's topic for a collection ends with its ID (persistent://tenant/database/ID).
        newest = db.execute("SELECT max(seq_id) FROM embeddings_queue WHERE topic LIKE ?",
                            (f"%/{self.id}",)).fetchone()[0]
        if newest is not None and applied.get(self.metadata_segment, -1) < newest:
            raise LayoutChanged(f"Collection {name}'s metadata segment has not applied the newest log entry.")
        self.vectors_applied = applied.get(self.vector_segment, -1)
        if db.execute("SELECT 1 FROM embedding_metadata_array a JOIN embeddings e ON e.id = a.id "
                      "WHERE e.segment_id = ? LIMIT 1", (self.metadata_segment,)).fetchone():
            raise LayoutChanged(f"Collection {name} holds list-valued metadata, which is not read here.")

    def _rows(self, ids=None):
        """(passage ID, key, value) for every metadata row, the document included, ordered by passage."""
        sql = """SELECT e.embedding_id, m.key, m.string_value, m.int_value, m.float_value, m.bool_value
                 FROM embeddings e LEFT JOIN embedding_metadata m ON m.id = e.id
                 WHERE e.segment_id = ?"""
        values = [self.metadata_segment]
        if ids is not None:
            sql += " AND e.embedding_id IN (SELECT value FROM json_each(?))"
            values.append(json.dumps(list(ids)))
        for key, field, string, integer, real, boolean in self.store.db.execute(sql + " ORDER BY e.id", values):
            if field is None:  # a passage with no metadata and no document
                yield key, None, None
            elif boolean is not None:
                yield key, field, bool(boolean)
            elif integer is not None:
                yield key, field, integer
            elif real is not None:
                yield key, field, real
            else:
                yield key, field, string

    def records(self, ids=None):
        """{passage ID: (text, metadata)} as Chroma's `get` returns them, for these IDs (all if None). Holds the
        text in memory, so ask for the passages to be written, not for the whole collection."""
        found = {}
        for key, field, value in self._rows(ids):
            entry = found.setdefault(key, [None, {}])
            if field == DOCUMENT_KEY:
                entry[0] = value
            elif field is not None:
                entry[1][field] = value
        return {key: (text, metadata) for key, (text, metadata) in found.items()}

    def passages(self):
        """{passage ID: Passage} for the whole collection, one passage's rows at a time."""
        found, current, text, metadata = {}, None, None, {}

        def done():
            if current is not None:
                if current in found:
                    raise Damaged(f"Passage {current} appears twice in collection {self.name}.")
                digest = None if text is None else hashlib.sha256(text.encode()).hexdigest()
                found[current] = Passage(digest, metadata_digest(metadata))

        for key, field, value in self._rows():
            if key != current:
                done()
                current, text, metadata = key, None, {}
            if field == DOCUMENT_KEY:
                text = value
            elif field is not None:
                metadata[field] = value
        done()
        return found

    def ids(self):
        return [row[0] for row in self.store.db.execute(
            "SELECT embedding_id FROM embeddings WHERE segment_id = ? ORDER BY id", (self.metadata_segment,))]

    def where_not(self, field, allowed):
        """How many passages have no string `field` in `allowed` (a missing field counts)."""
        values = self.store.db.execute(
            """SELECT m.string_value FROM embeddings e LEFT JOIN embedding_metadata m ON m.id = e.id AND m.key = ?
               WHERE e.segment_id = ?""", (field, self.metadata_segment))
        return sum(1 for (value,) in values if value is None or value not in allowed)

    def vectors(self):
        return Vectors(self)


class Vectors:
    """The vectors of a collection: its vector files, mapped page by page, overlaid with the log's unflushed writes."""

    def __init__(self, collection):
        self.collection = collection
        folder = collection.store.directory / collection.vector_segment
        self.rows, self.lengths, self.data = {}, None, None
        # A hidden file, such as the Mac's .DS_Store, is not one of the index's files.
        if folder.is_dir() and not (folder / "header.bin").is_file() and any(
                not path.name.startswith(".") for path in folder.iterdir()):
            raise Damaged(f"The vector index in {folder} has files but no header.bin.")
        if (folder / "header.bin").is_file():
            self._map(folder, collection.dimension)
        if self.data is None and collection.space != "cosine":
            raise LayoutChanged(f"Collection {collection.name} has no vector files yet, and records no distance.")
        self.pending = self._pending()
        self._check_ids()

    def _map(self, folder, dimension):
        header = (folder / "header.bin").read_bytes()
        if len(header) < HEADER.size:
            raise Damaged(f"The vector index header in {folder} is cut short: {len(header)} bytes, not {HEADER.size}.")
        (version, level0_offset, _, count, size, label_offset, data_offset, *_) = HEADER.unpack(header[:HEADER.size])
        if version != HEADER_VERSION:
            raise LayoutChanged(f"The vector index in {folder} has format {version}, not {HEADER_VERSION}.")
        if (label_offset - data_offset) != 4 * dimension or label_offset + 8 > size:
            raise LayoutChanged(f"The vector index in {folder} does not hold {dimension}-number vectors.")
        data_file, length_file = folder / "data_level0.bin", folder / "length.bin"
        needed = (data_file, length_file, folder / "link_lists.bin") if count else (data_file, length_file)
        if missing := [path.name for path in needed if not path.is_file()]:
            raise Damaged(f"The vector index in {folder} has no {' or '.join(missing)}.")
        if data_file.stat().st_size < count * size or length_file.stat().st_size < 4 * count:
            raise Damaged(f"The vector files in {folder} are shorter than their header says ({count:,} vectors).")
        if count == 0:  # an index saved before anything was flushed to it: every vector is still in the log
            return
        try:
            with open(folder / "index_metadata.pickle", "rb") as file:  # written by Chroma beside its own index
                labels_by_id = dict(pickle.load(file)["id_to_label"])
        except (OSError, EOFError, pickle.UnpicklingError, KeyError, TypeError, ValueError) as error:
            raise Damaged(f"The vector index's ID map in {folder} is missing or cannot be read: {error!r}") from error
        elements = np.memmap(data_file, dtype=np.uint8, mode="r", shape=(count, size))
        labels = np.ascontiguousarray(elements[:, label_offset:label_offset + 8]).view("<u8").ravel()
        deleted = (elements[:, level0_offset + 2] & DELETED_MARK).astype(bool)
        live = {}
        for row, (label, gone) in enumerate(zip(labels.tolist(), deleted.tolist(), strict=True)):
            if not gone:
                if label in live:
                    raise Damaged(f"Label {label} is live twice in the vector index in {folder}.")
                live[label] = row
        self.rows = {key: live[label] for key, label in labels_by_id.items() if label in live}
        self.data = elements
        # A cosine index keeps unit vectors and their lengths apart; another space would need other arithmetic.
        sample = np.asarray(elements[:min(count, 64), data_offset:label_offset]).copy().view("<f4")
        if not np.allclose(np.linalg.norm(sample, axis=1), 1, atol=1e-3):
            raise LayoutChanged(f"The vector index in {folder} does not hold unit vectors, as a cosine index does.")
        self.data_offset, self.label_offset = data_offset, label_offset
        self.lengths = np.memmap(length_file, dtype="<f4", mode="r", shape=(count,))

    def _pending(self):
        """{passage ID: vector or None (deleted)} from the log entries the vector files do not hold yet, applied in
        order as Chroma applies them: an add leaves an existing passage alone, an update leaves a missing one alone."""
        collection = self.collection
        state = {}
        for key, operation, blob, encoding in collection.store.db.execute(
                "SELECT id, operation, vector, encoding FROM embeddings_queue WHERE topic LIKE ? AND seq_id > ? "
                "ORDER BY seq_id", (f"%/{collection.id}", collection.vectors_applied)):
            present = state[key] is not None if key in state else key in self.rows
            if operation == DELETE:
                state[key] = None
                continue
            if operation not in (ADD, UPDATE, UPSERT):
                raise LayoutChanged(f"Chroma's log holds operation {operation}, which is not read here.")
            if blob is None:
                if operation != UPDATE:
                    raise LayoutChanged(f"Chroma's log adds passage {key} without a vector.")
                continue  # a metadata-only update keeps the vector
            if encoding != "FLOAT32":
                raise LayoutChanged(f"Chroma's log holds a vector encoded as {encoding}.")
            vector = np.frombuffer(blob, dtype="<f4")
            if len(vector) != collection.dimension:
                raise Damaged(f"Chroma's log holds a {len(vector)}-number vector for passage {key}.")
            if operation == ADD and present or operation == UPDATE and not present:
                continue
            state[key] = vector
        return state

    def _check_ids(self):
        """The passages with a vector must be exactly those the metadata segment holds."""
        held = set(self.rows)
        for key, vector in self.pending.items():
            (held.add if vector is not None else held.discard)(key)
        listed = set(self.collection.ids())
        if held != listed:
            # Damaged files would show this too, but so would a log or label behaviour this module misreads, and
            # Chroma itself then knows better: read through Chroma, and the notice says so.
            raise LayoutChanged(f"Collection {self.collection.name} lists {len(listed):,} passages but its vector "
                                f"files and log hold {len(held):,}, or other ones.")

    def get(self, ids):
        """The vectors of these passages, as Chroma's `get` returns them (see the module's note), in a float32 array."""
        ids = list(ids)
        out = np.empty((len(ids), self.collection.dimension), dtype=np.float32)
        in_files = [i for i, key in enumerate(ids) if key not in self.pending]
        if in_files:
            rows = np.fromiter((self.rows[ids[i]] for i in in_files), dtype=np.int64, count=len(in_files))
            units = np.ascontiguousarray(self.data[rows, self.data_offset:self.label_offset]).view("<f4")
            out[in_files] = units * self.lengths[rows][:, None]
        for i, key in enumerate(ids):
            if key in self.pending:
                if self.pending[key] is None:
                    raise KeyError(key)
                out[i] = self.pending[key]
        return out

    def order(self, ids):
        """These IDs in the order their vectors lie in the file, so reading them goes forward through it."""
        return sorted(ids, key=lambda key: self.rows.get(key, -1))


# Reading a store must not write to it. Chroma does in one case: a collection whose vector index holds no flushed
# vectors yet (its header counts none, or it has no files) while the log holds some has that index written out when
# a read applies the log to it, unused space included, and that space holds whatever the process's memory held there.
# A store that is a bundle, or is copied into one, would then carry the reading process's memory. Only the collection
# being read is written: another collection of the same store is left alone. Such a collection has fewer vectors than
# Chroma's sync threshold (1,000), so its store is read from a private copy holding the database and that collection's
# vector files alone; a collection whose vectors are flushed is read in place, where reading changes only Chroma's
# lock row in the database.
COPY_LIMIT = 256 * 2**20  # the largest private copy readable makes; a store needing a larger one is refused
_COPIES = {}  # (store, collection, its database's size and time) -> private copy, removed when the process exits


class CopyTooLarge(RuntimeError):
    """Reading a collection in place would rewrite its files, and a private copy would be larger than COPY_LIMIT."""


def rewrites_on_read(directory, collection) -> bool:
    """Whether reading this collection of a store through Chroma would rewrite its vector index's files. True when it
    cannot tell; False when the store or the collection does not exist (Chroma would make or refuse it)."""
    directory = Path(directory)
    path = directory / DATABASE
    if not path.is_file():
        return False
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            found = db.execute("SELECT id FROM collections WHERE name = ?", (collection,)).fetchone()
            if found is None:
                return False
            segments = [row[0] for row in db.execute(
                "SELECT id FROM segments WHERE type = ? AND collection = ?", (VECTOR_SEGMENT, found[0]))]
            if all(_flushed(directory / segment) for segment in segments):
                return False
            logged = db.execute("SELECT 1 FROM embeddings_queue WHERE topic LIKE ? LIMIT 1",
                                (f"%/{found[0]}",)).fetchone()
            return logged is not None
    except (sqlite3.Error, OSError, struct.error):
        return True


def _flushed(folder):
    """Whether a vector index's files hold at least one vector."""
    header = folder / "header.bin"
    if not header.is_file():
        return False
    _, _, _, count = struct.unpack("<IQQQ", header.read_bytes()[:28])
    return count > 0


def _vector_folders(directory, collection):
    """The folders of this collection's vector segments, or every folder in the store when its database can't say."""
    try:
        path = Path(directory) / DATABASE
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            return [Path(directory) / row[0] for row in db.execute(
                "SELECT s.id FROM segments s JOIN collections c ON c.id = s.collection "
                "WHERE s.type = ? AND c.name = ?", (VECTOR_SEGMENT, collection))]
    except (sqlite3.Error, OSError):
        return [folder for folder in Path(directory).iterdir() if folder.is_dir()]


def _size(path):
    path = Path(path)
    if path.is_file():
        return path.stat().st_size
    return sum(file.stat().st_size for file in path.rglob("*") if file.is_file()) if path.is_dir() else 0


def readable(directory, collection) -> Path:
    """The directory to open a store from with Chroma to read one collection: the store itself, or a private copy if
    reading that collection in place would rewrite its files (rewrites_on_read). The copy holds the database and that
    collection's vector files only, lasts until the process ends, and is refused (CopyTooLarge) past COPY_LIMIT."""
    directory = Path(directory)
    if not rewrites_on_read(directory, collection):
        return directory
    database = directory / DATABASE
    stat = database.stat()
    key = (directory.resolve(), collection, stat.st_size, stat.st_mtime_ns)
    if key not in _COPIES:  # one copy per state of the store, however often a process opens it
        folders = [folder for folder in _vector_folders(directory, collection) if folder.is_dir()]
        size = stat.st_size + sum(_size(folder) for folder in folders)
        if size > COPY_LIMIT:
            raise CopyTooLarge(
                f"Reading collection {collection!r} of {directory} in place would let Chroma rewrite its vector files "
                f"from this process's memory, and a private copy would take {size:,} bytes, more than the "
                f"{COPY_LIMIT:,} allowed. Its vector index holds no flushed vectors: rebuild it or flush it first.")
        copy = TemporaryDirectory(prefix="chroma-read-")
        target = Path(copy.name) / directory.name
        target.mkdir()
        shutil.copy2(database, target / DATABASE)
        for folder in folders:
            shutil.copytree(folder, target / folder.name)
        _COPIES[key] = copy
    return Path(_COPIES[key].name) / directory.name


def zero_unused(folder):
    """Overwrite with zeros the space a copied vector index holds beyond its vectors, which Chroma may have filled
    from a process's memory: past the counted elements in data_level0.bin and past their lengths in length.bin."""
    header = folder / "header.bin"
    if not header.is_file():
        return
    _, _, _, count, size = struct.unpack("<IQQQQ", header.read_bytes()[:36])
    for name, used in (("data_level0.bin", count * size), ("length.bin", 4 * count)):
        path = folder / name
        if not path.is_file() or path.stat().st_size <= used:
            continue
        with open(path, "r+b") as file:
            file.seek(used)
            remaining = path.stat().st_size - used
            while remaining:
                chunk = min(remaining, 1 << 20)
                file.write(bytes(chunk))
                remaining -= chunk
