"""Which index a question runs against: an archive, its keyword index and its Chroma collection.

The full index is the repository's own and the default everywhere. A named index, such as the public one
without Bank of England passages, is chosen once and every step of a run (search, reading context, review,
investigation, retry) uses it.
"""

from dataclasses import dataclass, replace
from pathlib import Path

from scripts.indexing.embeddings import COLLECTION
from scripts.sources.publishers import SOURCE_IDS
from scripts.sources.registry import REGISTRY, public_publishers

from .corpus import corpus_path
from .keyword import ARCHIVE, keyword_index_path, open_catalog


@dataclass(frozen=True)
class SearchIndex:
    name: str
    # Read for whole tables, adjacent paragraphs and workbook cells, and by the investigator's lookups.
    archive: Path
    keywords: Path
    collection: str
    # The Chroma folder that holds the collection.
    chroma: Path
    # The publishers whose documents it may show, or None for all. The public index reads the full archive,
    # so lookups by reference check `serves` before opening a document.
    publishers: frozenset[str] | None = None
    # Of those it would serve, the ones left out for now (scripts.sources.permissions); `publishers` lacks them too.
    withheld: frozenset[str] = frozenset()

    def without(self, withheld: frozenset[str]) -> "SearchIndex":
        """This index for work that may not read these publishers."""
        return replace(self, publishers=served_without(self.publishers, withheld), withheld=withheld) if withheld else self


def served_without(publishers: frozenset[str] | None, withheld: frozenset[str]) -> frozenset[str] | None:
    """The publishers an index serves (None: all) apart from those withheld now."""
    return (frozenset(SOURCE_IDS) if publishers is None else publishers) - withheld if withheld else publishers


def serves(publishers: frozenset[str] | None, publisher: str | None) -> bool:
    """Whether an index with these publishers may show a document from this publisher."""
    return publishers is None or publisher in publishers


def searchable_publishers(keywords: Path | None, publishers: frozenset[str] | None) -> frozenset[str]:
    """The publishers a search can name: those the index serves that have documents in it.

    A served publisher can have none: a source awaiting its first collection, or EIA's data API, which gives
    observations only. A search there would be paid for and come back empty without saying why. Read on every search,
    so a publisher counts as soon as an index with its documents is served. Without a keyword index nothing says what
    is held, and every served publisher counts.
    """
    served = frozenset(source for source in SOURCE_IDS if serves(publishers, source))
    if keywords is None or not keywords.is_file():
        return served
    with open_catalog(keywords) as (_, db):
        return served & {source for source, in db.execute("SELECT DISTINCT source_id FROM releases")}


def archive_index(archive: Path, name="full") -> SearchIndex:
    """An archive's full index, where the indexing step writes it: keyword index and Chroma beside the archive."""
    return SearchIndex(name, archive, keyword_index_path(archive), COLLECTION, archive.parent / "chroma")


def public_name(archive: Path) -> Path:
    """The path the public corpus and keyword index are named after; it holds no archive."""
    return archive.with_name(f"{archive.stem}-public.sqlite3")


def public_corpus_path(archive: Path) -> Path:
    return corpus_path(public_name(archive))


# The public collection's own Chroma store, beside the full one's. Until it exists (python -m scripts.deploy.public_store
# --move), the public collection is kept in the full one's store, as it always was; renaming it away goes back to that.
SEPARATE_STORE_SUFFIX = "-public"


def separate_public_store(chroma: Path) -> Path:
    """Where the public collection's own store goes, beside the full collection's store at chroma."""
    chroma = Path(chroma)
    return chroma.with_name(chroma.name + SEPARATE_STORE_SUFFIX)


def public_store(chroma: Path) -> Path:
    """The Chroma store holding the public collection: its own store once it has one, else the full one's."""
    separate = separate_public_store(chroma)
    return separate if (separate / "chroma.sqlite3").is_file() else Path(chroma)


def public_index(archive: Path, registry=REGISTRY) -> SearchIndex:
    """An archive's public index: the publishers whose text may go on a public site, built beside the full index by
    `python -m scripts.indexing --build-public`. Lookups by reference read the full archive but refuse the others.
    """
    return SearchIndex("public", archive, keyword_index_path(public_name(archive)), f"{COLLECTION}-public",
                       public_store(archive.parent / "chroma"), public_publishers(registry))


FULL = archive_index(ARCHIVE)
PUBLIC = public_index(ARCHIVE)

INDEXES = {index.name: index for index in (FULL, PUBLIC)}


def named_index(name: str) -> SearchIndex:
    if name not in INDEXES:
        raise KeyError(f"Unknown index {name!r}. Use one of: {', '.join(INDEXES)}.")
    return INDEXES[name]


def saved_index(row: dict) -> SearchIndex | None:
    """The index a saved run answered from, or None for a run on the default index.

    A named index other than the full one is found by its name. Otherwise a run that recorded an archive
    answered from that archive's full index, as runs always have.
    """
    if row.get("index") and row["index"] != FULL.name:
        return named_index(row["index"])
    return archive_index(Path(row["archive"])) if row.get("archive") else None
