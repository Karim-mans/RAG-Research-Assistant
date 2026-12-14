"""Which index a question runs against: an archive, its keyword index and its Chroma collection.

The full index is the repository's own and the default everywhere. A named index, such as the public one
without Bank of England passages, is chosen once and every step of a run (search, reading context, review,
investigation, retry) uses it.
"""

from dataclasses import dataclass
from pathlib import Path

from scripts.indexing.embeddings import COLLECTION

from .keyword import ARCHIVE, keyword_index_path


@dataclass(frozen=True)
class SearchIndex:
    name: str
    # Read for whole tables, adjacent paragraphs and workbook cells, and by the investigator's lookups.
    archive: Path
    keywords: Path
    collection: str
    # The Chroma folder that holds the collection.
    chroma: Path


def archive_index(archive: Path, name="full") -> SearchIndex:
    """An archive's full index, where the indexing step writes it: keyword index and Chroma beside the archive."""
    return SearchIndex(name, archive, keyword_index_path(archive), COLLECTION, archive.parent / "chroma")


FULL = archive_index(ARCHIVE)
INDEXES = {FULL.name: FULL}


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
