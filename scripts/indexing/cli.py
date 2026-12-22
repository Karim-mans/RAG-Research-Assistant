"""Build the search indexes from the archive, or preview a search.

With no action, export the passage corpus and embed new passages into Chroma (uses OpenAI). Then run
--build-keywords for the BM25 index, and --build-public for the public index (no paid calls). --summarize SOURCE_ID first writes a model summary of each document into the
archive (uses OpenAI, changes the archive); the next export puts it in every passage heading. --query previews hybrid search; add --keyword-only to search BM25 alone.
"""

import argparse
from contextlib import closing
import os
from pathlib import Path

import bm25s
import chromadb
from dotenv import load_dotenv
from openai import OpenAI
import tiktoken

from scripts.ingestion.sections import source_location
from scripts.ingestion.storage import ROOT
from scripts.retrieval.corpus import SearchFilters, corpus_path, open_corpus, read_passages
from scripts.retrieval.index import public_corpus_path, public_index, public_store
from scripts.retrieval.hybrid import CANDIDATES, RESULTS, hybrid_search
from scripts.retrieval.keyword import TOKEN_OPTIONS, build_keyword_index, keyword_hits, keyword_index_path, open_keyword_index
from scripts.sources.registry import REGISTRY

from .embeddings import COLLECTION, MODEL, article_embedder, index_passages
from .export import export_corpus
from .public import build_public_index, matching_collection
from .summaries import summarize_source


def print_hit(rank, hit, scores):
    meta = hit.metadata
    location = meta.get("locator") or source_location([], meta["paragraph_start"], meta["paragraph_end"])
    print(f"{rank}. {meta['canonical_url']} | {meta.get('published_on', 'publication date unavailable')} | "
          f"snapshot {meta['snapshot_id']} | {location}\n{scores}\n{hit.text}\n")


def keyword_search(keywords, query, filters, limit):
    """Print the BM25 ranking alone. Runs locally from the keyword index."""
    tokens = bm25s.tokenize(query, return_ids=False, **TOKEN_OPTIONS)[0]
    with open_keyword_index(keywords) as (model, db):
        hits = keyword_hits(model, db, tokens, limit, filters.snapshot_ids(db))
    for hit in hits:
        print_hit(hit.keyword_rank, hit, f"BM25 {hit.bm25:.2f}")
    if not hits:
        print("No passages matched the query terms.")


def hybrid_preview(collection, keywords, query, filters, limit):
    """Print the fused keyword and vector ranking, before Cohere reranking."""
    if not collection.count():
        raise SystemExit("There are no indexed passages to search.")
    if not keywords.is_file():
        print("Using vector search only. Run --build-keywords to enable hybrid search.")
    results = hybrid_search(collection, query, keywords if keywords.is_file() else None, filters=filters, limit=limit)
    for rank, hit in enumerate(results.fused, 1):
        print_hit(rank, hit, f"RRF {hit.rrf:.5f} | keyword rank {hit.keyword_rank} | vector rank {hit.vector_rank}")
    if not results.fused:
        print("No passages matched this search.")


def embed_corpus(client, corpus, embedder=None, before_embedding=None):
    """Embed the corpus passages that are new or changed in the full collection (paid). Returns (added, skipped).

    before_embedding: see index_passages.
    """
    collection = client.get_or_create_collection(
        COLLECTION, embedding_function=embedder or article_embedder(), configuration={"hnsw": {"space": "cosine"}}
    )
    with closing(open_corpus(corpus)) as db:
        added, skipped = index_passages(collection, read_passages(db), before_embedding)
    print(f"Embedded {added} new or changed passages. Skipped {skipped} already indexed.")
    return added, skipped


def embed(client, db_path, corpus):
    """Export the corpus, then embed the passages that are not yet in the collection."""
    export_corpus(db_path, corpus, tiktoken.encoding_for_model(MODEL))
    embed_corpus(client, corpus)


class MixedStore(Exception):
    """The public collection's own store holds another collection."""


def public_client(client):
    """The client of the store holding the public collection, and whether it is a client of its own (to close).

    Once the public collection has its own store (scripts.indexing.public_store), it is written there and nowhere
    else; that store may hold nothing but the public collection."""
    settings = client.get_settings()
    if not settings.is_persistent:
        return client, False
    store = public_store(Path(settings.persist_directory))
    if store == Path(settings.persist_directory):
        return client, False
    return chromadb.PersistentClient(path=str(store)), True


def check_separate(client, name):
    """Refuse a public store that holds any collection but the public one: the full index never goes there."""
    if others := sorted(collection.name for collection in client.list_collections() if collection.name != name):
        raise MixedStore(f"The public collection's own store also holds {', '.join(others)}. It must hold "
                         f"{name} alone, since it is copied into bundles; find out how they got there first.")


def build_public(client, db_path, embedder=None, registry=REGISTRY, public=None):
    """Build the public index from the full corpus and collection: the publishers sources.json marks public.
    public is the client of the public collection's store, when the caller holds one; by default it is found."""
    index = public_index(db_path, registry)
    embedder = embedder or article_embedder()
    full = client.get_collection(COLLECTION, embedding_function=embedder)
    own = False
    if public is None:
        public, own = public_client(client)
    try:
        if public is not client:
            check_separate(public, index.collection)
        collection = matching_collection(public, full, index.collection, embedder)
        settings = client.get_settings()  # a store on disk is compared from its files, without loading vector indexes
        store = Path(settings.persist_directory) if settings.is_persistent else None
        public_settings = public.get_settings()
        public_dir = Path(public_settings.persist_directory) if public_settings.is_persistent else None
        counts = build_public_index(corpus_path(db_path), full, public_corpus_path(db_path), index.keywords,
                                    collection, index.publishers, store, public_dir)
    finally:
        if own:
            public.close()
    print(f"Public index: kept {counts['kept']:,} passages, left out {counts['left_out']:,} "
          f"(publishers not marked public in sources.json). Collection {index.collection}, keywords {index.keywords.parent}. "
          f"Wrote {counts['vectors_written']:,} new or changed vectors and {counts['metadata_updated']:,} metadata changes.")
    return counts


def main():
    parser = argparse.ArgumentParser(prog="uv run python -m scripts.indexing", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--db", type=Path, default=ROOT / "data/eia.sqlite3")
    parser.add_argument("--chroma-dir", type=Path, default=ROOT / "data/chroma")
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--export-passages", action="store_true", help="Write the passage corpus from the archive. Runs locally.")
    actions.add_argument("--build-keywords", action="store_true", help="Build the BM25 index from the passage corpus. Runs locally.")
    actions.add_argument("--build-public", action="store_true",
                         help="Build the public index (publishers marked public in sources.json) beside the full one, copying its vectors. "
                              "Runs locally; build the full keyword index and collection first.")
    actions.add_argument("--summarize", metavar="SOURCE_ID",
                         help="Write a model summary for each document of this publisher that has none, into the archive. "
                              "Paid, and it writes to the archive; run it after migrating and before exporting.")
    actions.add_argument("--query", help="Preview a search and show the source passages")
    parser.add_argument("--limit", type=int, help="With --summarize, summarize at most this many documents")
    search = parser.add_argument_group("search options (with --query)")
    search.add_argument("--keyword-only", action="store_true", help="Search only the BM25 index: no API keys or vectors needed")
    search.add_argument("-k", type=int, default=RESULTS, help=f"Results to show (default {RESULTS}, at most {CANDIDATES})")
    search.add_argument("--source-id", help="Limit the search to a publisher's source ID")
    search.add_argument("--published-from", help="Earliest release date (YYYY-MM-DD, inclusive)")
    search.add_argument("--published-through", help="Latest release date (YYYY-MM-DD, inclusive)")
    args = parser.parse_args()
    keywords, corpus = keyword_index_path(args.db), corpus_path(args.db)

    if args.limit is not None and (not args.summarize or args.limit < 1):
        parser.error("--limit takes a positive number and applies to --summarize.")
    if args.summarize:
        if not args.db.is_file():
            parser.error(f"Snapshot database does not exist: {args.db}")
        load_dotenv(ROOT / ".env")
        if not os.getenv("OPENAI_API_KEY"):
            parser.error("Set OPENAI_API_KEY in the project .env file or your environment.")
        summarize_source(args.db, args.summarize, OpenAI(), tiktoken.encoding_for_model(MODEL), limit=args.limit)
        return

    if args.query is None:
        if any((args.keyword_only, args.source_id, args.published_from, args.published_through)):
            parser.error("Search options apply to --query.")
        if args.build_public:
            if not corpus.is_file():
                parser.error("Export the passage corpus first with --export-passages.")
            # Chroma rebuilds the collections' embedding function, which wants a key; nothing is embedded.
            os.environ.setdefault("OPENAI_API_KEY", "unused")
            build_public(chromadb.PersistentClient(path=str(args.chroma_dir)), args.db)
            return
        if args.build_keywords:
            if not corpus.is_file():
                parser.error("Export the passage corpus first with --export-passages.")
            count = build_keyword_index(keywords, corpus)
            print(f"Built the BM25S index for {count:,} passages in {keywords.parent}.")
            return
        if not args.db.is_file():
            parser.error(f"Snapshot database does not exist: {args.db}")
        if args.export_passages:
            count = export_corpus(args.db, corpus, tiktoken.encoding_for_model(MODEL))
            print(f"Exported {count:,} passages to {corpus}.")
            return

    if args.query is not None:
        if not args.query.strip():
            parser.error("Enter a nonempty search query.")
        if not 1 <= args.k <= CANDIDATES:
            parser.error(f"Choose -k from 1 to {CANDIDATES}.")
        try:
            filters = SearchFilters(args.source_id, args.published_from, args.published_through)
        except ValueError as error:
            parser.error(str(error))
        if args.keyword_only:
            if not keywords.is_file():
                parser.error("Build the keyword index first with --build-keywords.")
            keyword_search(keywords, args.query, filters, args.k)
            return

    load_dotenv(ROOT / ".env")
    if not os.getenv("OPENAI_API_KEY"):
        parser.error("Set OPENAI_API_KEY in the project .env file or your environment.")
    client = chromadb.PersistentClient(path=str(args.chroma_dir))
    if args.query is None:
        embed(client, args.db, corpus)
        return
    try:
        collection = client.get_collection(COLLECTION, embedding_function=article_embedder())
    except chromadb.errors.NotFoundError:
        parser.exit(1, "Index the articles before searching.\n")
    try:
        hybrid_preview(collection, keywords, args.query, filters, args.k)
    except ValueError as error:
        parser.error(str(error))
