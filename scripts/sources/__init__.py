"""Special handling for particular publications, used when indexing and answering.

Generic collection, storage and search live in scripts.ingestion and scripts.retrieval; each publisher's
scraper lives in scripts.ingestion.collectors. Code here knows the structure of one kind of release:
CPI editions from BLS and ONS, EIA Short-Term Energy Outlook editions, and corporate financial filings.
"""
