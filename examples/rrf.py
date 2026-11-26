"""Run the imports and functions first, then select the setup and search blocks."""

from pathlib import Path
import sys
from textwrap import shorten

import chromadb
from dotenv import load_dotenv

start = Path(__file__).resolve().parent if "__file__" in globals() else Path.cwd()
root = next(p for p in (start, *start.parents) if (p / "scripts/indexing/cli.py").is_file())
if str(root) not in sys.path:
    sys.path.insert(0, str(root))

from scripts.indexing.embeddings import COLLECTION, article_embedder
from scripts.retrieval.dense import vector_hits
from scripts.retrieval.hybrid import RESULTS, fuse
from scripts.retrieval.keyword import search_bm25


def show(label, hits, score_field):
    print(f"\n{label} ({len(hits)} passages)")
    for rank, hit in enumerate(hits, 1):
        body = hit.text.partition("\n\n")[2] or hit.text
        print(f"{rank}. [{getattr(hit, score_field):.4f}] {hit.metadata['title']} · {shorten(body, width=100)}")
        if score_field == "rrf":
            print(f"   BM25 rank {hit.keyword_rank or '—'} · Chroma rank {hit.vector_rank or '—'}")


if __name__ == "__main__":
    # Open the saved Chroma collection once per session.
    load_dotenv(root / ".env")
    client = chromadb.PersistentClient(path=str(root / "data/chroma"))
    collection = client.get_collection(COLLECTION, embedding_function=article_embedder())

    question = "What drove changes in U.S. natural gas prices in early 2025?"

    # 1. Search by keyword.
    bm25_hits = search_bm25(question, k=50)
    show("BM25", bm25_hits, "bm25")

    # 2. Search by meaning. OpenAI embeds the question for Chroma.
    chroma_hits = vector_hits(collection, question, 50)
    show("Chroma", chroma_hits, "cosine")

    # 3. Fuse the two lists already in memory.
    selected = fuse(bm25_hits, chroma_hits, RESULTS)
    show("Selected by RRF", selected, "rrf")

    # In the Interactive Window, inspect individual hits with bm25_hits[0].text or selected[0].metadata.
