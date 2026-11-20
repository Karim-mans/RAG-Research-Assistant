"""Index saved passages for keyword and vector search, or query their combined ranking."""

import argparse
from contextlib import closing
from dataclasses import dataclass
from itertools import batched
import json
import os
from pathlib import Path
import re
import sqlite3
import sys

import chromadb
from chromadb.utils.embedding_functions import OpenAIEmbeddingFunction
from dotenv import load_dotenv
from openai import APIConnectionError, APIStatusError
import tiktoken


ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))

from scripts.ingestion.evidence import html_table_blocks, prepare_files
from scripts.hybrid_search import SearchFilters, hybrid_search
from scripts.keyword_search import build_keyword_index, keyword_index_path
from scripts.passage_corpus import Passage, corpus_path, open_corpus, read_passages, save_corpus

MODEL = "text-embedding-3-small"
TOKEN_LIMIT = 256
OVERLAP_LIMIT = 48
# Change the collection version when changing the model or chunk boundaries.
COLLECTION = "article-passages-openai-3-small-v2"

SENTENCE_END = re.compile(r"""[.!?]+["'”’\])]*(?=\s|$)""")
ABBREVIATION = re.compile(r"\b(?:(?:[a-z]\.)+|(?:Dr|Mr|Mrs|Ms|Prof|No|Fig|St|vs)\.)$", re.I)


def fitting_prefix(text, encoding, limit, heading=""):
    """Take a Unicode-safe prefix, preferring a word boundary when a split is needed."""
    tokens = encoding.encode_ordinary(heading + text)
    if len(tokens) <= limit:
        return text
    prefix = encoding.decode_bytes(tokens[:limit]).decode("utf-8", errors="ignore")[len(heading):]
    if prefix and not text[len(prefix)].isspace() and " " in prefix:
        prefix = prefix.rsplit(" ", 1)[0]
    prefix = prefix.rstrip()
    while len(encoding.encode_ordinary(heading + prefix)) > limit:
        prefix = prefix[:-1].rstrip()
    return prefix


def split_sentences(paragraph):
    """Yield sentence text and whether it ends with terminal punctuation."""
    start = 0
    for match in SENTENCE_END.finditer(paragraph):
        end = match.end()
        sentence = paragraph[start:end].strip()
        if end < len(paragraph) and ABBREVIATION.search(sentence):
            continue
        yield sentence, True
        start = end
    if paragraph[start:].strip():
        yield paragraph[start:].strip(), False


def paragraph_parts(paragraph, heading, encoding):
    """Keep a paragraph whole when possible. Flag only complete sentences for reuse."""
    sentences = list(split_sentences(paragraph))
    if len(encoding.encode_ordinary(heading + paragraph)) <= TOKEN_LIMIT:
        tail, complete = sentences[-1]
        yield paragraph, tail if complete else ""
        return
    for sentence, complete in sentences:
        part = fitting_prefix(sentence, encoding, TOKEN_LIMIT, heading)
        if part == sentence:
            yield part, sentence if complete else ""
            continue
        while part:
            yield part, ""
            sentence = sentence[len(part):].lstrip()
            part = fitting_prefix(sentence, encoding, TOKEN_LIMIT, heading)


@dataclass
class ArticleChunk:
    text: str
    paragraph_start: int
    paragraph_end: int
    overlap: str


def chunks_with_overlap(title, paragraphs, byline, encoding):
    heading = fitting_prefix(title.strip(), encoding, 64) + "\n\n"
    body = tail = overlap = ""
    first = last = 0
    for number, paragraph in enumerate(paragraphs, 1):
        paragraph = paragraph.strip()
        if not paragraph or paragraph == byline:
            continue
        for piece, next_tail in paragraph_parts(paragraph, heading, encoding):
            separator = " " if number == last else "\n\n"
            joined = body + separator + piece
            if body and len(encoding.encode_ordinary(heading + joined)) <= TOKEN_LIMIT:
                body = joined
            else:
                if body:
                    yield ArticleChunk(heading + body, first, last, overlap)
                overlap = ""
                body, first = piece, number
                if tail and len(encoding.encode_ordinary(tail)) <= OVERLAP_LIMIT:
                    joined = tail + separator + piece
                    if len(encoding.encode_ordinary(heading + joined)) <= TOKEN_LIMIT:
                        body, first, overlap = joined, last, tail
            last, tail = number, next_tail
    if body:
        yield ArticleChunk(heading + body, first, last, overlap)


def article_chunks(title, paragraphs, byline, encoding):
    """Yield title-prefixed text and one-based positions in the saved paragraph array."""
    for chunk in chunks_with_overlap(title, paragraphs, byline, encoding):
        yield chunk.text, chunk.paragraph_start, chunk.paragraph_end


def evidence_sections(doc, *, include_original=False):
    """Original article paragraphs keep their old IDs and citation offsets."""
    meta = doc.get("metadata", {})
    if meta.get("pdf_text_version"):
        pages = meta.get("pdf_pages", doc.get("paragraphs", []))
        for number, page in enumerate(pages, 1):
            if page.strip():
                lines = [line.strip() for line in page.splitlines() if line.strip()]
                yield f"page-{number}", lines, [f"PDF p. {number}"] * len(lines)
        if not include_original:
            return
    parsed = meta.get("parsed_evidence")
    if parsed:
        yield "file", parsed["paragraphs"], parsed["locations"]
    if not parsed or include_original:
        yield "body", doc.get("paragraphs", []), doc.get("locations", [])
    for n, table in enumerate(doc.get("tables", []), 1):
        if rows := list(html_table_blocks([dict(table, ordinal=n)])):
            locations, text = zip(*rows)
            yield f"table-{n}", text, locations
    for n, visual in enumerate(doc.get("visuals", []), 1):
        labels = [visual.get("description"), visual.get("caption_and_credit")]
        caption = " · ".join(dict.fromkeys(label for label in labels if label))
        if caption:
            yield f"figure-{n}", [caption], [f"Figure {n}"]


def located_text(paragraphs, locations):
    return [f"{loc} · {text}" for loc, text in zip(locations, paragraphs, strict=True)] if locations else paragraphs


def source_location(locations, first, last):
    if not locations:
        return f"paragraphs {first}–{last}"
    start, end = locations[first - 1], locations[last - 1]
    return start if start == end else f"{start} – {end}"


def passages(db, encoding, snapshot_id=None):
    query = """
        SELECT m.document_id, m.source_id, m.snapshot_id, m.content_hash, m.title,
               m.canonical_url, m.published_on, m.retrieved_at, m.byline, s.document_json
        FROM document_metadata AS m JOIN snapshots AS s ON s.id = m.snapshot_id
    """
    args = () if snapshot_id is None else (snapshot_id,)
    if args:
        query += " WHERE m.snapshot_id=?"
    rows = db.execute(query + " ORDER BY m.snapshot_id", args)
    for row in rows:
        metadata = dict(row)
        doc = json.loads(metadata.pop("document_json"))
        byline = metadata.pop("byline")
        if not metadata["document_id"]:
            raise ValueError("Document ID missing. Run scripts/ingest_eia.py --migrate-metadata.")
        metadata = {key: value for key, value in metadata.items() if value is not None}
        prefix = f"{row['document_id']}:{row['snapshot_id']}:{row['content_hash']}"
        for section, texts, locations in evidence_sections(doc):
            page = int(section[5:]) if section.startswith("page-") else None
            title = f"{row['title']} · PDF p. {page}" if page else row["title"]
            chunks = chunks_with_overlap(title, texts if page else located_text(texts, locations), byline, encoding)
            for ordinal, chunk in enumerate(chunks, 1):
                suffix = str(ordinal) if section == "body" else f"{section}.{ordinal}"
                detail = {"section": section} if section != "body" else {}
                if page:
                    detail.update(pdf_page=page, evidence_type="pdf_text")
                elif section.startswith("table-"):
                    detail["evidence_type"] = "html_table"
                elif doc["metadata"].get("document_type") == "source_file" and row["canonical_url"].split("?")[0].lower().endswith(".xlsx"):
                    detail["evidence_type"] = "workbook"
                if locations:
                    detail["locator"] = source_location(locations, chunk.paragraph_start, chunk.paragraph_end)
                yield Passage(f"{prefix}:{suffix}", chunk.text, {
                    **metadata, **detail, "paragraph_start": chunk.paragraph_start, "paragraph_end": chunk.paragraph_end,
                    "overlap_tokens": len(encoding.encode_ordinary(chunk.overlap)),
                })


def index_passages(collection, records):
    added = skipped = 0
    for batch in batched(records, 64):
        existing = set(collection.get(ids=[record.id for record in batch], include=[])["ids"])
        missing = [record for record in batch if record.id not in existing]
        if missing:
            collection.upsert(
                ids=[record.id for record in missing],
                documents=[record.text for record in missing],
                metadatas=[record.metadata for record in missing],
            )
        added += len(missing)
        skipped += len(existing)
    return added, skipped


def print_search_scores(results):
    """Show Chroma's ranking for a single question using this collection's cosine metric."""
    distances = results["distances"][0]
    print("Cosine similarity = 1 − distance. Higher similarity ranks first.")
    print(f"{'Rank':>4}  {'Similarity':>10}  {'Distance':>8}  {'Snapshot':>8}  {'Chunk':>5}  Source location")
    rows = zip(results["ids"][0], results["metadatas"][0], distances, strict=True)
    for rank, (record_id, meta, distance) in enumerate(rows, 1):
        chunk = record_id.rsplit(":", 1)[-1]
        print(f"{rank:4}  {1 - distance:10.4f}  {distance:8.4f}  {meta['snapshot_id']:8}  {chunk:>5}  "
              f"{meta.get('locator') or source_location([], meta['paragraph_start'], meta['paragraph_end'])}")
    if len(distances) >= 2:
        print(f"The top two similarity scores differ by {distances[1] - distances[0]:.4f}.")
    print()


def article_embedder():
    return OpenAIEmbeddingFunction(
        model_name=MODEL, api_key_env_var="OPENAI_API_KEY", api_base="https://api.openai.com/v1"
    )


def search_passages(collection, query, limit=3):
    return collection.query(query_texts=[query], n_results=min(limit, collection.count()),
                            include=["documents", "metadatas", "distances"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=ROOT / "data/eia.sqlite3")
    parser.add_argument("--chroma-dir", type=Path, default=ROOT / "data/chroma")
    parser.add_argument("--source-id", help="Limit a search to a publisher's source ID")
    parser.add_argument("--published-from", help="Earliest release date (YYYY-MM-DD, inclusive)")
    parser.add_argument("--published-through", help="Latest release date (YYYY-MM-DD, inclusive)")
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--query", help="Search indexed snapshots and show their source passages")
    actions.add_argument("--prepare-only", action="store_true", help="Parse local files without calling OpenAI")
    actions.add_argument("--export-passages", action="store_true", help="Write the local passage text corpus from the source archive")
    actions.add_argument("--keywords-only", action="store_true",
                         help="Build the standalone BM25 index from the local passage corpus")
    args = parser.parse_args()
    if any((args.source_id, args.published_from, args.published_through)) and args.query is None:
        parser.error("Publisher and date filters apply to --query.")
    keywords = keyword_index_path(args.db)
    corpus = corpus_path(args.db)
    if args.query is None and not args.keywords_only and not args.db.is_file():
        parser.error(f"Snapshot database does not exist: {args.db}")
    if args.prepare_only:
        with closing(sqlite3.connect(args.db, timeout=30)) as db:
            added = prepare_files(db, args.db.resolve().parent)
        print(f"Prepared {added} new source files locally.")
        return
    if args.keywords_only:
        if not corpus.is_file():
            parser.error("Export the passage corpus first with --export-passages.")
        count = build_keyword_index(keywords, corpus)
        print(f"Built the BM25S index for {count:,} passages in {keywords.parent}.")
        return
    if args.export_passages:
        with closing(open_corpus(args.db)) as db:
            db.row_factory = sqlite3.Row
            count = save_corpus(corpus, passages(db, tiktoken.encoding_for_model(MODEL)))
        print(f"Exported {count:,} passages to {corpus}.")
        return
    load_dotenv(ROOT / ".env")
    if not os.getenv("OPENAI_API_KEY"):
        parser.error("Set OPENAI_API_KEY in the project .env file or your environment.")
    embedding = article_embedder()
    if args.query is not None and not args.query.strip():
        parser.error("Enter a nonempty search query.")

    client = chromadb.PersistentClient(path=str(args.chroma_dir))
    if args.query is not None:
        try:
            collection = client.get_collection(COLLECTION, embedding_function=embedding)
        except chromadb.errors.NotFoundError:
            parser.exit(1, "Index the articles before searching.\n")
        count = collection.count()
        if not count:
            parser.exit(1, "There are no indexed passages to search.\n")
        if not keywords.is_file():
            print("Using vector search only. Run --keywords-only to enable hybrid search.")
        try:
            filters = SearchFilters(args.source_id, args.published_from, args.published_through)
            results = hybrid_search(collection, args.query, keywords if keywords.is_file() else None, filters=filters)
        except ValueError as error:
            parser.error(str(error))
        if not results.fused:
            print("No passages matched this search.")
        for rank, hit in enumerate(results.fused, 1):
            meta = hit.metadata
            print(f"{rank}. {meta['canonical_url']} | {meta.get('published_on', 'publication date unavailable')} | "
                  f"snapshot {meta['snapshot_id']} | {meta.get('locator') or source_location([], meta['paragraph_start'], meta['paragraph_end'])}\n"
                  f"RRF {hit.rrf:.5f} | keyword rank {hit.keyword_rank} | vector rank {hit.vector_rank}\n{hit.text}\n")
        return

    encoding = tiktoken.encoding_for_model(MODEL)
    collection = client.get_or_create_collection(
        COLLECTION, embedding_function=embedding, configuration={"hnsw": {"space": "cosine"}}
    )
    with closing(sqlite3.connect(args.db, timeout=30)) as db:
        prepare_files(db, args.db.resolve().parent)
        db.row_factory = sqlite3.Row
        save_corpus(corpus, passages(db, encoding))
    with closing(open_corpus(corpus)) as db:
        added, skipped = index_passages(collection, read_passages(db))
    print(f"Embedded {added} new passages. Skipped {skipped} already indexed.")


if __name__ == "__main__":
    try:
        main()
    except APIStatusError as error:
        if error.code in {"insufficient_quota", "credit_balance_exhausted"}:
            sys.exit(f"OpenAI API credits unavailable ({error.code}). Check the linked API organization's "
                     "balance at https://platform.openai.com/settings/organization/billing/overview "
                     "and rerun the command.")
        sys.exit(f"OpenAI request failed (HTTP {error.status_code}, {error.code}). "
                 "After resolving the API error, rerun the command.")
    except APIConnectionError:
        sys.exit("Could not reach the OpenAI API. Check the connection and rerun the command.")
