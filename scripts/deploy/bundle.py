"""Versioned bundles of the public index: pack on the Mac, install where the app runs, switch and roll back.

A bundle is one tar file holding everything the app reads to answer from an index: the passage corpus (which the
citation viewer also reads), the current keyword index generation and one Chroma collection. Its manifest records
the passage count, digests of the passage IDs and of their text, the publishers, plus the tar file's size and digest. Where the
app runs, bundles are unpacked under <root>/bundles/<version>; <root>/current points at the one being served and
<root>/previous at the one before, kept for rollback. A switch deletes nothing, because a running process keeps
the bundle it opened until it restarts; prune() deletes the others once the app has restarted.

Nothing is served until it has been checked against its manifest. activate() is that step, so the daily index
update can reuse it for an index it built in place.
"""

from contextlib import closing
from dataclasses import asdict, dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import struct
import tarfile
from tempfile import TemporaryDirectory, mkdtemp

import chromadb
from filelock import FileLock

from scripts.indexing import chroma_store
from scripts.retrieval.corpus import corpus_path, open_corpus
from scripts.retrieval.index import SearchIndex
from scripts.retrieval.keyword import Damaged as keyword_damage, keyword_index_path, open_keyword_index
from scripts.sources.registry import REGISTRY, public_publishers

# Names inside a bundle. The archive itself is not shipped; the corpus and keyword index are named after it.
ARCHIVE_NAME = "index.sqlite3"
CHROMA_DIR = "chroma"
CHROMA_DB = "chroma.sqlite3"  # a Chroma store's database, beside one folder per segment
MANIFEST = "manifest.json"
BUNDLE = "bundle.tar"
# Chroma vectors read and written per call when copying a collection.
BATCH = 1000


class BundleError(Exception):
    """The index cannot be packed, or a bundle cannot be served. Whatever was serving keeps serving."""


@dataclass(frozen=True)
class Index:
    """One index: the archive path its corpus and keyword index are named after, and its Chroma collection."""

    archive: Path
    chroma_dir: Path
    collection: str

    @property
    def corpus(self):
        return corpus_path(self.archive)

    @property
    def keywords(self):
        return keyword_index_path(self.archive)

    def open_collection(self):
        return chromadb.PersistentClient(path=str(self.chroma_dir)).get_collection(self.collection)


@dataclass(frozen=True)
class Manifest:
    version: str
    collection: str
    passage_count: int
    passage_ids_sha256: str  # of the sorted passage IDs, one per line
    passage_text_sha256: str  # of the sorted lines "ID sha256(text)", one per passage
    publishers: tuple
    bundle_bytes: int | None = None
    bundle_sha256: str | None = None

    def to_json(self):
        return json.dumps(asdict(self), indent=2)

    @classmethod
    def from_json(cls, text):
        fields = json.loads(text)
        return cls(**{**fields, "publishers": tuple(fields["publishers"])})


class FolderStore:
    """A folder standing in for the private bucket: <version>/manifest.json and <version>/bundle.tar."""

    def __init__(self, path):
        self.path = Path(path)

    def versions(self):
        if not self.path.is_dir():
            return []
        # Unfinished uploads are hidden folders.
        return sorted(p.name for p in self.path.iterdir() if not p.name.startswith(".") and (p / MANIFEST).is_file())

    def put(self, manifest, bundle_file):
        """Publish the bundle and its manifest together; a version is listed only once both are in place."""
        destination = self.path / manifest.version
        if destination.exists():
            raise BundleError(f"Version {manifest.version} is already in the bundle store.")
        self.path.mkdir(parents=True, exist_ok=True)
        upload = Path(mkdtemp(dir=self.path, prefix=".upload-"))
        try:
            shutil.copyfile(bundle_file, upload / BUNDLE)
            (upload / MANIFEST).write_text(manifest.to_json())
            upload.rename(destination)
        finally:
            shutil.rmtree(upload, ignore_errors=True)

    def manifest(self, version):
        path = self.path / version / MANIFEST
        if not path.is_file():
            raise BundleError(f"Version {version} is not in the bundle store.")
        try:
            return Manifest.from_json(path.read_text())
        except (ValueError, TypeError) as error:
            raise BundleError(f"The manifest of {version} is unreadable: {error}") from error

    def fetch(self, version, destination):
        try:
            shutil.copyfile(self.path / version / BUNDLE, destination)
        except FileNotFoundError as error:
            raise BundleError(f"Version {version} has no bundle file in the store.") from error


def _check_version(version):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", version):
        raise BundleError(f"Use letters, digits, '.', '_' and '-' in a version name, not {version!r}.")


def _digest(lines):
    return hashlib.sha256("\n".join(sorted(lines)).encode()).hexdigest()


def _file_sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        while chunk := file.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


@dataclass(frozen=True)
class _Contents:
    """What a part of an index holds: its passage IDs, and a digest of each passage's text by ID."""

    texts: dict  # passage ID → sha256 of its text

    @property
    def count(self):
        return len(self.texts)

    @property
    def ids_sha256(self):
        return _digest(self.texts)

    @property
    def text_sha256(self):
        return _digest(f"{key} {self.texts[key]}" for key in self.texts)


def _contents(rows):
    texts = {}
    for key, text in rows:
        if text is None:
            raise BundleError(f"Passage {key} has no stored text.")
        if key in texts:
            raise BundleError(f"Passage {key} appears twice.")
        texts[key] = hashlib.sha256(text.encode()).hexdigest()
    return _Contents(texts)


def _corpus_contents(db):
    return _contents(db.execute("SELECT id, text FROM passages"))


def _corpus_publishers(db):
    return {row[0] for row in db.execute("SELECT DISTINCT r.source_id FROM passages JOIN releases r USING(snapshot_id)")}


def _collection_contents(collection):
    def rows():  # one batch at a time, so the collection's text is never all in memory at once
        offset = 0
        while (batch := collection.get(include=["documents"], limit=BATCH, offset=offset))["ids"]:
            yield from zip(batch["ids"], batch["documents"], strict=True)
            offset += len(batch["ids"])
    return _contents(rows())


def _stored_contents(index):
    """The collection's contents read from its store's files, without loading its vector index; None if the files
    cannot be read as tested, and the collection is then read through Chroma."""
    try:
        with chroma_store.Store(index.chroma_dir) as store:
            passages = store.collection(index.collection).passages()
    except chroma_store.LayoutChanged as error:
        print(f"Reading collection {index.collection} through Chroma: {error}", flush=True)
        return None
    except chroma_store.Damaged as error:
        raise BundleError(f"Collection {index.collection}'s files are damaged, so it is not served: {error}") from error
    for key, passage in passages.items():
        if passage.text_sha256 is None:
            raise BundleError(f"Passage {key} has no stored text.")
    return _Contents({key: passage.text_sha256 for key, passage in passages.items()})


def describe(index, version):
    """The manifest of an index, after checking that its corpus, keyword index and collection hold the same passages."""
    with closing(open_corpus(index.corpus)) as db:
        corpus, publishers = _corpus_contents(db), _corpus_publishers(db)
    try:
        with open_keyword_index(index.keywords) as (model, catalog):
            keywords = _corpus_contents(catalog)
            model_count = model.scores["num_docs"] if model is not None else 0
    except (keyword_damage, sqlite3.Error) as error:  # an empty or cut-short file, after a full disk or power cut
        raise BundleError(f"The keyword index {index.keywords.parent} cannot be read: {error}") from error
    vectors = _stored_contents(index)
    # The client is closed afterwards, so the vector index it loaded is not still held when the next one is read.
    with closing(chromadb.PersistentClient(path=str(chroma_store.readable(index.chroma_dir, index.collection)))) as client:
        collection = client.get_collection(index.collection)
        if vectors is None:
            vectors = _collection_contents(collection)
        _check_vectors(collection, list(vectors.texts))
    for part, contents in {"keyword index": keywords, "Chroma collection": vectors}.items():
        if contents.ids_sha256 != corpus.ids_sha256:
            raise BundleError(f"The {part} holds {contents.count:,} passages and the corpus {corpus.count:,}, "
                              f"or their IDs differ.")
        if contents.text_sha256 != corpus.text_sha256:
            raise BundleError(f"The {part} and the corpus hold different text for the same passage IDs.")
    if model_count != corpus.count:
        raise BundleError(f"The keyword model scores {model_count:,} passages and the corpus holds {corpus.count:,}.")
    return Manifest(version, index.collection, corpus.count, corpus.ids_sha256, corpus.text_sha256,
                    tuple(sorted(publishers)))


FOUND_WITHIN = 1e-4  # the distance from a vector at which a search for it counts as finding it
DIAGNOSTIC_RESULTS = 100  # how many neighbours a failed vector check looks through to explain itself


def check_vector_index(index):
    """Run describe's vector check alone, without comparing the index's parts."""
    with closing(chromadb.PersistentClient(path=str(chroma_store.readable(index.chroma_dir, index.collection)))) as client:
        collection = client.get_collection(index.collection)
        _check_vectors(collection, collection.get(include=[])["ids"])


def _check_vectors(collection, ids):
    """A stored vector must find itself, which IDs alone do not show: the vector index loads and holds it."""
    if not ids:
        return
    probe = collection.get(ids=[ids[-1]], include=["embeddings"])["embeddings"][0]
    nearest = collection.query(query_embeddings=[probe], n_results=1, include=["distances"])
    if not nearest["distances"][0] or nearest["distances"][0][0] > FOUND_WITHIN:
        # What the search saw, so a rare failure explains itself: the probe, what came back, and whether a wider
        # search reaches it at all. The wider search is bounded, so it stays small on the 2 GB server.
        wider = min(len(ids), DIAGNOSTIC_RESULTS)
        found = collection.query(query_embeddings=[probe], n_results=wider, include=["distances"])
        raise BundleError(
            f"The Chroma collection's vector index does not find a stored vector: passage {ids[-1]!r} of "
            f"{len(ids):,} came back as {list(zip(nearest['ids'][0], nearest['distances'][0], strict=True))!r}; "
            f"a search for the nearest {wider:,} returned {len(found['ids'][0]):,}, the probe "
            f"{'among them' if ids[-1] in found['ids'][0] else 'not among them'}.")


def _check_publishers(publishers, registry):
    excluded = set(publishers) - public_publishers(registry)
    if excluded:
        raise BundleError("The index holds passages of publishers the source registry does not allow publicly "
                          f"(licence fields and \"public_index\": true): {', '.join(sorted(excluded))}. "
                          "Build the public index without them.")


def stage(index, directory):
    """Copy an index into the bundle layout at directory: corpus, current keyword generation, one collection."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    target = bundled(directory, index.collection)
    with closing(open_corpus(index.corpus)) as source, closing(sqlite3.connect(target.corpus)) as copy:
        source.backup(copy)
    with FileLock(str(index.keywords) + ".lock"):  # a keyword rebuild cannot delete the generation mid-copy
        generation = index.keywords.read_text().strip()
        target.keywords.parent.mkdir()
        shutil.copytree(index.keywords.parent / generation, target.keywords.parent / generation)
    target.keywords.write_text(generation)

    _copy_store(index.chroma_dir, index.collection, target.chroma_dir)
    return target


def _copy_store(source, collection, target):
    """Copy one collection's Chroma store as files, so no vector index is loaded into memory: the store's database
    and only this collection's segment folders. The other collections (the full index, Bank of England included)
    are then deleted from the copied database, which is compacted into the target so none of their text remains.
    Nothing may write to the source store meanwhile; the daily run holds the archive's writer lock."""
    with closing(sqlite3.connect((source / CHROMA_DB).as_uri() + "?mode=ro", uri=True)) as db:
        segments = [row[0] for row in db.execute(
            "SELECT s.id FROM segments s JOIN collections c ON c.id = s.collection WHERE c.name = ?", (collection,))]
        if not segments:
            raise BundleError(f"The Chroma store at {source} has no collection {collection}.")
        full = target.with_name(target.name + "-full")  # the copy that still holds the other collections
        full.mkdir()
        with closing(sqlite3.connect(full / CHROMA_DB)) as copy:
            db.backup(copy)
    try:
        target.mkdir()
        for segment in segments:
            if (source / segment).is_dir():  # a small collection may not have written its vector index yet
                shutil.copytree(source / segment, target / segment)
                # Space past the vectors holds whatever the writing process's memory held: none of it is shipped.
                chroma_store.zero_unused(target / segment)
                _refuse_deleted(_deleted_vectors(target / segment), collection)
        with closing(chromadb.PersistentClient(path=str(full))) as client:
            for other in client.list_collections():
                if other.name != collection:
                    client.delete_collection(other.name)
        # VACUUM INTO writes the compacted copy straight to the target, with no temporary copy of the whole database.
        with closing(sqlite3.connect(full / CHROMA_DB)) as db:
            db.execute("VACUUM INTO ?", (str(target / CHROMA_DB),))
    finally:
        shutil.rmtree(full)
    with closing(sqlite3.connect(target / CHROMA_DB)) as db:
        # Chroma's log keeps the text of passages deleted since it was last purged.
        logged = db.execute("SELECT count(*) FROM embeddings_queue WHERE id NOT IN "
                            "(SELECT embedding_id FROM embeddings)").fetchone()[0]
    _refuse_deleted(logged, collection)


def _deleted_vectors(folder):
    """The vectors a Chroma vector index (hnswlib's files, format 1) keeps marked deleted in its level-0 lists."""
    version, offset, _, count, size = struct.unpack("<IQQQQ", (folder / "header.bin").read_bytes()[:36])
    if version != 1:
        raise BundleError(f"The vector index in {folder} has format {version}, which staging does not know.")
    deleted = 0
    with open(folder / "data_level0.bin", "rb") as data:
        for element in range(count):
            data.seek(element * size + offset + 2)  # the byte holding the deleted mark
            deleted += data.read(1)[0] & 1
    return deleted


def _refuse_deleted(count, collection):
    if count:
        raise BundleError(f"Collection {collection} still holds {count:,} deleted passages in its files, which a "
                          "copy would ship. Build it again without them: delete the collection, then run "
                          "python -m scripts.indexing --build-public.")


def bundled(directory, collection):
    """The index inside a bundle directory."""
    return Index(Path(directory) / ARCHIVE_NAME, Path(directory) / CHROMA_DIR, collection)


def forecast_digest(directory):
    """Bind the optional checked forecast files to a bundle. Older bundles have no such directory."""
    folder = Path(directory) / "forecasts"
    if folder.is_symlink():
        raise BundleError("Forecast directory must be inside the bundle")
    if not folder.exists():
        return None
    files = list(folder.iterdir())
    if not files or any(path.is_symlink() or not path.is_file() for path in files):
        raise BundleError("Invalid forecast directory")
    return _digest(f"{path.name} {_file_sha256(path)}" for path in files)


def verify(directory, manifest, *, registry=REGISTRY, forecasts_sha256=None):
    """Raise BundleError unless the index in directory is exactly the one the manifest describes."""
    if forecast_digest(directory) != forecasts_sha256:
        raise BundleError("Forecast files differ from the checked build")
    _check_publishers(manifest.publishers, registry)
    try:
        found = describe(bundled(directory, manifest.collection), manifest.version)
    except BundleError:
        raise
    except Exception as error:  # a missing or unreadable part: the bundle is incomplete
        raise BundleError(f"Bundle {manifest.version} is incomplete or unreadable: {error!r}") from error
    if found.passage_text_sha256 != manifest.passage_text_sha256 and \
            found.passage_ids_sha256 == manifest.passage_ids_sha256:
        raise BundleError(f"Bundle {manifest.version} holds the manifest's passage IDs, but their text differs.")
    expected = (manifest.passage_count, manifest.passage_ids_sha256, tuple(manifest.publishers))
    if (found.passage_count, found.passage_ids_sha256, found.publishers) != expected:
        raise BundleError(f"Bundle {manifest.version} holds {found.passage_count:,} passages of "
                          f"{', '.join(found.publishers)}; its manifest says {manifest.passage_count:,} of "
                          f"{', '.join(manifest.publishers)}, or the passage IDs differ.")


def _unpack(bundle_file, manifest, directory):
    if (bundle_file.stat().st_size, _file_sha256(bundle_file)) != (manifest.bundle_bytes, manifest.bundle_sha256):
        raise BundleError(f"Bundle {manifest.version} is truncated or corrupted: its size or digest does not "
                          f"match the manifest.")
    with tarfile.open(bundle_file) as tar:
        tar.extractall(directory, filter="data")


def pack(index, store, version, *, registry=REGISTRY, work_dir=None):
    """Pack the index as a bundle under this version name and put it in the store.

    Refused if the index holds a publisher not marked public. Before uploading, the bundle is unpacked again and
    checked, as the server will, so a bundle that would not install is never published.
    """
    _check_version(version)
    manifest = describe(index, version)
    _check_publishers(manifest.publishers, registry)
    with TemporaryDirectory(dir=work_dir, prefix="bundle-") as tmp:
        staged = Path(tmp) / "staged"
        stage(index, staged)
        bundle_file = Path(tmp) / BUNDLE
        with tarfile.open(bundle_file, "w") as tar:
            for path in sorted(staged.iterdir()):
                tar.add(path, arcname=path.name)
        shutil.rmtree(staged)
        manifest = Manifest(**{**asdict(manifest), "bundle_bytes": bundle_file.stat().st_size,
                               "bundle_sha256": _file_sha256(bundle_file)})
        unpacked = Path(tmp) / "unpacked"
        _unpack(bundle_file, manifest, unpacked)
        verify(unpacked, manifest, registry=registry)
        store.put(manifest, bundle_file)
    return manifest


def install(store, version, root, *, registry=REGISTRY):
    """Fetch a bundle, check it against its manifest and only then serve it. The previous bundle is kept."""
    _check_version(version)
    root = Path(root)
    manifest = store.manifest(version)
    if manifest.version != version:
        raise BundleError(f"The manifest under {version} names version {manifest.version}.")
    root.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=root, prefix=".incoming-") as tmp:
        bundle_file = Path(tmp) / BUNDLE
        store.fetch(version, bundle_file)
        _unpack(bundle_file, manifest, Path(tmp) / version)
        bundle_file.unlink()
        activate(root, Path(tmp) / version, manifest, registry=registry)
    return manifest


def activate(root, directory, manifest, *, registry=REGISTRY, forecasts_sha256=None):
    """Serve the index in directory (bundle layout) once it matches its manifest; until then nothing changes.

    directory must be on the same disk as root, so moving it into place is a rename.
    """
    _check_version(manifest.version)
    bundles = Path(root) / "bundles"
    if (bundles / manifest.version).exists():
        raise BundleError(f"Bundle {manifest.version} is already installed; use switch to serve it.")
    verify(directory, manifest, registry=registry, forecasts_sha256=forecasts_sha256)
    (Path(directory) / MANIFEST).write_text(manifest.to_json())
    bundles.mkdir(parents=True, exist_ok=True)
    with _lock(root):  # a prune cannot see the new bundle before it is current
        Path(directory).rename(bundles / manifest.version)
        _switch(root, manifest.version)


def _link(root, name, version):
    """Point root/name at a bundle in one step, so a reader sees the old target or the new one, never neither."""
    link = Path(root) / name
    temporary = Path(root) / f".{name}.new"
    temporary.unlink(missing_ok=True)
    temporary.symlink_to(Path("bundles") / version)
    os.replace(temporary, link)


def _target(root, name):
    link = Path(root) / name
    return Path(os.readlink(link)).name if link.is_symlink() else None


def _lock(root):
    """One switch or prune at a time under root."""
    return FileLock(str(Path(root) / ".bundles.lock"))


def switch(root, version):
    """Serve an installed bundle; the one serving until now becomes the previous one. Nothing is deleted."""
    with _lock(root):
        _switch(root, version)


def _switch(root, version):
    _check_version(version)
    root = Path(root)
    if not (root / "bundles" / version / MANIFEST).is_file():
        raise BundleError(f"Bundle {version} is not installed.")
    current = _target(root, "current")
    if current == version:
        return
    if current:
        _link(root, "previous", current)
    _link(root, "current", version)


def prune(root, *, rollback_to=None):
    """Delete the bundles that are neither current nor the one kept for a rollback, and return their versions.

    The one kept is rollback_to, where that is installed and not being served, and becomes the previous one; otherwise
    it is the previous one. After a failed switch is undone the previous one is the bundle that failed, while the
    server's rollback still goes to the one before (deploy/aws/site.sh), and one the nightly run built is nowhere else.

    A process keeps the bundle it opened until it restarts, so run this once the app has restarted on the current
    bundle, never as part of a switch.
    """
    with _lock(root):
        current = _target(root, "current")
        if current is None:
            raise BundleError(f"No bundle is being served under {root}, so nothing is pruned.")
        installed = {path.name: path for path in (Path(root) / "bundles").iterdir() if path.is_dir()}
        if rollback_to in installed and rollback_to != current:
            _link(root, "previous", rollback_to)
        removed = sorted(set(installed) - set(status(root).values()))
        for version in removed:
            shutil.rmtree(installed[version])
        return removed


def rollback(root):
    """Serve the previous bundle again; the one rolled back from becomes the previous one."""
    previous = _target(root, "previous")
    if previous is None:
        raise BundleError("There is no previous bundle to roll back to.")
    switch(root, previous)


def status(root):
    return {name: _target(root, name) for name in ("current", "previous")}


def served(root):
    """The index being served now. Paths are resolved, so a reader keeps one bundle even if a switch follows."""
    current = Path(root) / "current"
    if not current.is_symlink():
        raise BundleError(f"No bundle is installed under {root}.")
    directory = current.resolve()
    return bundled(directory, Manifest.from_json((directory / MANIFEST).read_text()).collection)


def served_index(root, archive, *, registry=REGISTRY):
    """The public index the app answers from: the current bundle's keyword index and collection.

    Lookups by reference (whole tables, adjacent paragraphs, workbook cells) read the full archive on the app's
    private disk, which is never served whole; they refuse the publishers the registry keeps off the public index.
    Refused if the bundle holds a publisher the registry no longer allows publicly: install checked it against the
    registry of its day, and a switch or rollback does not check again.
    """
    current = served(root)
    _check_publishers(Manifest.from_json((current.archive.parent / MANIFEST).read_text()).publishers, registry)
    return SearchIndex("public", Path(archive), current.keywords, current.collection, current.chroma_dir,
                       public_publishers(registry))
