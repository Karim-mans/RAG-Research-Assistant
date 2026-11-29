"""Special handling for particular publications, used when indexing.

Generic collection, storage and search live in scripts.ingestion and scripts.retrieval; each publisher's
scraper lives in scripts.ingestion.collectors. Code here knows the structure of one kind of release: it tags
BLS and ONS CPI editions with the month they report on, so search can filter by reference month.
"""
