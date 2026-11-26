"""Build the search indexes from the archive: passage corpus, BM25 keyword index and Chroma vectors.

Indexes are derived from the archive and can be rebuilt at any time. Collection lives in scripts.ingestion,
query-time search in scripts.retrieval.
"""
