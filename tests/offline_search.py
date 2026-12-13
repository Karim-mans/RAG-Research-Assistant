"""A tiny real keyword index, a temporary vector store and a pretend reranker, for testing searches offline."""

from contextlib import closing
import zlib

import chromadb
from chromadb import EmbeddingFunction
from chromadb.config import Settings

from scripts.retrieval.corpus import Passage, open_corpus, read_passages, save_corpus
from scripts.retrieval.keyword import build_keyword_index, keyword_index_path


class PretendReranker:
    """Ranks the refs listed in first ahead of the rest, which keep their candidate order, and records each call."""

    def __init__(self, first=(), *, units=1, error=None):
        self.first, self.units, self.error, self.calls = list(first), units, error, []

    def __call__(self, query, passages, *, top_n):
        self.calls.append({"query": query, "passages": dict(passages), "top_n": top_n})
        if self.error:
            raise self.error
        ranked = [ref for ref in self.first if ref in passages] + [ref for ref in passages if ref not in self.first]
        return ranked[:top_n], self.units


class WordCounts(EmbeddingFunction):
    """A deterministic local embedding: each word adds one to a hashed dimension."""

    def __init__(self):
        pass  # Chroma warns about an embedding function that does not define __init__

    def __call__(self, input):
        vectors = []
        for text in input:
            vector = [0.0] * 64
            for word in text.lower().split():
                vector[zlib.crc32(word.strip(".,").encode()) % 64] += 1.0
            vectors.append(vector)
        return vectors

    @staticmethod
    def name():
        return "word-counts"

    def get_config(self):
        return {}

    @staticmethod
    def build_from_config(config):
        return WordCounts()


def passage(source, snapshot, place, body, *, month=None, title=None, heading=None, **meta):
    """One passage of a document; month tags its edition with the month it reports on."""
    title = title or f"{source} document {snapshot}"
    tags = {"reference_period": month} if month else {}
    return Passage(f"{source}:{snapshot}:h:{place}", f"{heading or title}\n\n{body}",
                   {"source_id": source, "snapshot_id": snapshot, "title": title, "content_hash": "h",
                    "canonical_url": f"https://example.org/{snapshot}", "published_on": "2025-03-01",
                    "section": "body", "paragraph_start": place, "paragraph_end": place, **tags, **meta})


def tiny_index(root, records):
    """Build a keyword index and a vector store holding the records; return the keyword path and the collection."""
    corpus = root / "archive.passages.sqlite3"
    save_corpus(corpus, records)
    keywords = keyword_index_path(root / "archive.sqlite3")
    build_keyword_index(keywords, corpus)
    with closing(open_corpus(corpus)) as db:
        saved = list(read_passages(db))  # as the export stores them: edition months live in the releases table
    client = chromadb.PersistentClient(path=str(root / "chroma"), settings=Settings(anonymized_telemetry=False))
    collection = client.create_collection("passages", embedding_function=WordCounts(), metadata={"hnsw:space": "cosine"})
    collection.add(ids=[p.id for p in saved], documents=[p.text for p in saved], metadatas=[p.metadata for p in saved])
    return keywords, collection
