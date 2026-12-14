"""Versioned bundles of the public index: pack on the Mac, install where the app runs, switch and roll back.

A bundle is one tar file holding everything the app reads to answer from an index: the passage corpus (which the
citation viewer also reads), the current keyword index generation and one Chroma collection. Its manifest records
the passage count, a digest of the passage IDs and the publishers, plus the tar file's size and digest. Where the
app runs, bundles are unpacked under <root>/bundles/<version>; <root>/current points at the one being served and
<root>/previous at the one before, kept for rollback. Older bundles are deleted after each switch.

Nothing is served until it has been checked against its manifest. activate() is that step, so the daily index
update (spec 6) can reuse it for an index it built in place.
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
import tarfile
from tempfile import TemporaryDirectory, mkdtemp

import chromadb
from filelock import FileLock

from scripts.retrieval.corpus import corpus_path, open_corpus
from scripts.retrieval.keyword import keyword_index_path, open_keyword_index
from scripts.sources.registry import REGISTRY, public_publishers

# Names inside a bundle. The archive itself is not shipped; the corpus and keyword index are named after it.
ARCHIVE_NAME = "index.sqlite3"
CHROMA_DIR = "chroma"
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


def _digest(ids):
    return hashlib.sha256("\n".join(sorted(ids)).encode()).hexdigest()


def _file_sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        while chunk := file.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def _corpus_contents(db):
    ids = [row[0] for row in db.execute("SELECT id FROM passages")]
    publishers = {row[0] for row in db.execute(
        "SELECT DISTINCT r.source_id FROM passages JOIN releases r USING(snapshot_id)")}
    return len(ids), _digest(ids), publishers


def _collection_ids(collection):
    ids = []
    while batch := collection.get(include=[], limit=BATCH, offset=len(ids))["ids"]:
        ids.extend(batch)
    return ids


def describe(index, version):
    """The manifest of an index, after checking that its corpus, keyword index and collection hold the same passages."""
    with closing(open_corpus(index.corpus)) as db:
        count, digest, publishers = _corpus_contents(db)
    with open_keyword_index(index.keywords) as (model, catalog):
        keyword_count, keyword_digest, _ = _corpus_contents(catalog)
        model_count = model.scores["num_docs"] if model is not None else 0
    collection = index.open_collection()
    collection_ids = _collection_ids(collection)
    for part, (n, d) in {"keyword index": (keyword_count, keyword_digest),
                         "Chroma collection": (len(collection_ids), _digest(collection_ids))}.items():
        if (n, d) != (count, digest):
            raise BundleError(f"The {part} holds {n:,} passages and the corpus {count:,}, or their IDs differ.")
    if model_count != count:
        raise BundleError(f"The keyword model scores {model_count:,} passages and the corpus holds {count:,}.")
    _check_vectors(collection, collection_ids)
    return Manifest(version, index.collection, count, digest, tuple(sorted(publishers)))


def _check_vectors(collection, ids):
    """A stored vector must find itself, which IDs alone do not show: the vector index loads and holds it."""
    if not ids:
        return
    probe = collection.get(ids=[ids[-1]], include=["embeddings"])["embeddings"][0]
    nearest = collection.query(query_embeddings=[probe], n_results=1, include=["distances"])
    if not nearest["distances"][0] or nearest["distances"][0][0] > 1e-4:
        raise BundleError("The Chroma collection's vector index does not find a stored vector.")


def _check_publishers(publishers, registry):
    excluded = set(publishers) - public_publishers(registry)
    if excluded:
        raise BundleError(f"The index holds passages of publishers not marked \"public_index\": true in the source registry: "
                          f"{', '.join(sorted(excluded))}. Build the public index without them.")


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

    # A fresh store holds only this collection, written compactly, whatever else shares the source store.
    source = index.open_collection()
    client = chromadb.PersistentClient(path=str(target.chroma_dir))
    copy = client.create_collection(index.collection, configuration=source.configuration)
    offset = 0
    while (batch := source.get(include=["embeddings", "documents", "metadatas"], limit=BATCH, offset=offset))["ids"]:
        copy.add(ids=batch["ids"], embeddings=batch["embeddings"], documents=batch["documents"],
                 metadatas=batch["metadatas"])
        offset += len(batch["ids"])
    client.close()  # everything on disk before the store is packed or moved
    return target


def bundled(directory, collection):
    """The index inside a bundle directory."""
    return Index(Path(directory) / ARCHIVE_NAME, Path(directory) / CHROMA_DIR, collection)


def verify(directory, manifest, *, registry=REGISTRY):
    """Raise BundleError unless the index in directory is exactly the one the manifest describes."""
    _check_publishers(manifest.publishers, registry)
    try:
        found = describe(bundled(directory, manifest.collection), manifest.version)
    except BundleError:
        raise
    except Exception as error:  # a missing or unreadable part: the bundle is incomplete
        raise BundleError(f"Bundle {manifest.version} is incomplete or unreadable: {error!r}") from error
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


def activate(root, directory, manifest, *, registry=REGISTRY):
    """Serve the index in directory (bundle layout) once it matches its manifest; until then nothing changes.

    directory must be on the same disk as root, so moving it into place is a rename.
    """
    _check_version(manifest.version)
    bundles = Path(root) / "bundles"
    if (bundles / manifest.version).exists():
        raise BundleError(f"Bundle {manifest.version} is already installed; use switch to serve it.")
    verify(directory, manifest, registry=registry)
    (Path(directory) / MANIFEST).write_text(manifest.to_json())
    bundles.mkdir(parents=True, exist_ok=True)
    Path(directory).rename(bundles / manifest.version)
    switch(root, manifest.version)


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


def switch(root, version):
    """Serve an installed bundle; the one serving until now becomes the previous one. Older bundles are deleted."""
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
    keep = {version, current}
    for old in (root / "bundles").iterdir():
        if old.name not in keep and old.is_dir():
            shutil.rmtree(old, ignore_errors=True)  # the switch is done; a leftover only costs disk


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
